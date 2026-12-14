#!/usr/bin/env python3
"""
sbhelper: the switchboard's helper (notes/design.md). Listens where the dial code's transparent
route points, speaks the Saturn's control channel, and holds UDP links to peer helpers.
While its Saturn is online it is in the lobby: it looks once in the matchmaker room, then waits there so the next
newcomer finds it, and every helper it links with is introduced to the rest (a mesh). A player asks another to
play; once accepted, either picks a game both have, both systems load it and the switchboard on that disc starts
it without a menu step. A launched game that redials reaches this helper and rejoins the same relay.

Environment (the daemon's launch contract): SBHELPER_HOST, SBHELPER_PORT, SBHELPER_PLAYER_FILE,
SBHELPER_NETLINK (directory holding netlink.py, for the matchmaker calls), SBHELPER_UDP_PORT, SBHELPER_UDP_HOST,
SBHELPER_LAN_ADDR (where LAN announces go; rigs and tests use 127.0.0.1 to stay off the real LAN),
SBHELPER_STATE_FILE (identity and recent peers; default beside the player file), SBHELPER_GAMES (games folders,
colon-separated; default: the `online` folders in the Saturn games locations found on this host),
SBHELPER_WEB_PORT / SBHELPER_WEB_HOST (the browser companion page; 0: none).
Python 3.5+, stdlib only (netlink.py brings its own imports).
"""

import argparse
import collections
import errno
import hashlib
import hmac
import ipaddress
import itertools
import json
import math
import logging
import os
import queue
import random
import re
import select
import selectors
import signal
import socket
import struct
import sys
import threading
import time
import types
import unicodedata
import zlib

VERSION = 7
AETHER_COMPAT = 1           # Aether's Card Manager requires this; bump when a change Aether must follow lands
MIN_SATURN_VERSION = 1
PICK_SATURN_VERSION = 4     # understands W_SWITCHING in STATE
LOBBY_SATURN_VERSION = 5    # pages STATE, asks/answers, sends touched in POLL, reads the WELCOME pending start
LOBBY_HELPER_VERSION = 6    # INFO carries the lobby fields; introductions and game lists between peers
ROOMS_HELPER_VERSION = 7    # rooms: D_ROOM, D_ROOM_REQ, D_ROOM_NO
CAP_NAME = 0x01
CAP_GAME = 0x02
CAP_PEERS = 0x04
CAP_PLAY = 0x08
CAP_GAMES = 0x10            # GAMES? and PICK
CAP_LAUNCH = 0x20           # PICK loads the disc here (a MiSTer)
CAP_LOBBY = 0x40            # ASK, ANSWER, ONLINE; STATE pages and its trailer
CAP_MENU = 0x80             # MY_GAMES and LOADING are taken; LOAD goes to a client with CAP_LOADS_DISCS
CAP_LOADS_DISCS = 0x100     # HELLO only: the client mounts images itself (a Satiator menu)
CAP_ROOMS = 0x200           # ROOMS?, ROOM?, ROOM_DO and the STATE trailer's room gens; a client: it shows rooms
CAP_LOBBY_DISC = 0x400      # WELCOME only: PICK of LOBBY_PICK loads the lobby disc here (a MiSTer with one)
CAP_SAVE = 0x800            # SAVE_PUT and SAVE? (a lockstep session's shared save); a client: it sends its SAVE_PUT
CAP_LINKTEST = 0x1000       # LT_GO: the link test disc's stream (notes/design.md, Link test)
CAP_MENU_RETURN = 0x2000    # HELLO only: a game disc's switchboard that takes LOAD of LOBBY_PICK (back to its menu)
CAP_PINGS = 0x4000          # HELLO only: STATE and ROOM add each row's ping, ROOM the Ready mask and the start's ms
CAP_DEBUG = 0x10000         # WELCOME: --debug-remote, PAD may come; HELLO: the client ORs PAD into its pad
CAP_KEEP_LINE = 0x20000     # WELCOME only: --keep-line, BYE_KEEP keeps the call for the menu's re-attach
CAP_UNATTENDED = 0x40000    # HELLO only: nobody is at this Saturn's pads (a test card driven remotely): never idle
CAP_ROSTER = 0x80000        # POLL's third byte is the roster gen held: STATE then has no rows while it stands
CAPS = (CAP_NAME | CAP_GAME | CAP_PEERS | CAP_PLAY | CAP_GAMES | CAP_LOBBY | CAP_MENU | CAP_ROOMS | CAP_SAVE |
        CAP_LINKTEST | CAP_ROSTER)

SYNC = 0xA5
ESC = 0x7D
PLUS = 0x2B
STUFFED = (SYNC, ESC, PLUS)
MIN_LEN = 2         # LEN covers TYPE..BODY
MAX_LEN = 128

T_HELLO, T_WELCOME, T_BYE = 0x01, 0x02, 0x03
T_SET_NAME, T_MY_GAME, T_POLL, T_STATE, T_TITLE_Q, T_TITLE = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15
T_GAMES_Q, T_GAMES, T_PICK, T_MY_GAMES, T_LOADING = 0x16, 0x17, 0x18, 0x19, 0x1A
T_FIND, T_CANCEL_FIND, T_DROP = 0x20, 0x21, 0x22
T_READY, T_UNREADY, T_START, T_GO, T_GO_ACK = 0x30, 0x31, 0x32, 0x33, 0x34
T_ASK, T_ANSWER, T_ONLINE, T_LOAD = 0x35, 0x36, 0x37, 0x38
T_ROOMS_Q, T_ROOMS, T_ROOM_Q, T_ROOM, T_ROOM_DO = 0x40, 0x41, 0x42, 0x43, 0x44
T_SAVE_PUT, T_SAVE_Q, T_SAVE = 0x45, 0x46, 0x47
SAVE_OWN = 2                # SAVE's has: the shared save is the asking Saturn's own (1: another's)
T_LT_GO = 0x50              # the link test disc: switch the call to its stream (GO_ACK answers)
T_PAD = 0x60                # --debug-remote, unasked, frame seq 0: seq u8, pad u16, fields u8 (pad_body)
T_OK, T_ERROR = 0x7E, 0x7F

E_VERSION, E_BAD_NAME, E_NEED_HELLO, E_BAD_BODY, E_STORE, E_NO_PEER, E_NO_LINKS, E_FULL = 1, 2, 3, 4, 5, 6, 7, 8
E_OTHER_GAME, E_BUSY, E_NO_MATCH, E_LAUNCH, E_NOT_PARTNER, E_NOT_PLAYABLE = 9, 10, 11, 12, 13, 14
E_NOT_HOST, E_NO_ROOM, E_PRIVATE, E_PLAYING, E_NO_GAME, E_NOBODY, E_SEAT = 15, 16, 17, 18, 19, 20, 21
E_STARTING = 22             # the room's game is starting: cancel the start first
E_NOT_IN_GAME, E_PORT_OFF = 23, 24     # live seating: that player does not run this game; no pad in that port

# STATE flags: a find in progress, and how the last one ended
F_FINDING, F_ROOM_BUSY, F_FIND_NONE, F_FIND_ERROR, F_FIND_KNOWN, F_FIND_FOUND = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
F_GAMES_BUSY = 0x40         # the games folder is being read: ask GAMES? again when it clears
F_RESULTS = F_FIND_NONE | F_FIND_ERROR | F_FIND_KNOWN | F_FIND_FOUND

# where a peer is (STATE and INFO); INFO carries W_PLAYING plus the partner's helper id
W_CONNECTING, W_SWITCHBOARD, W_WITH_ME, W_WITH_OTHER, W_AWAY, W_LOST, W_GONE, W_SWITCHING = 0, 1, 2, 3, 4, 5, 6, 7
W_LOADING, W_IDLE = 8, 9    # STATE to a lobby Saturn only; INFO says them with lobby flags
W_RETURNING = 10            # ... it left a game for the room and is on its way back (INFO: X_RETURNING)
W_RECONNECTING = 11         # the page only (a Saturn is sent W_RETURNING): its call dropped, its room is held
W_PLAYING = W_WITH_ME

# STATE row flags for a lobby Saturn (bytes 6 and 7): ours toward them, then theirs toward us
R_ASKED, R_PARTNER, R_READY = 0x01, 0x02, 0x04
R_THEY_ASKED, R_DECLINED, R_THEY_READY = 0x01, 0x02, 0x04

# STATE trailer: what our lobby is doing
LB_OFF, LB_LOOKING, LB_IN, LB_IDLE_LEFT, LB_OFFLINE, LB_FULL, LB_GONE_LEFT = 0, 1, 2, 3, 4, 5, 6

ROLE_WAIT, ROLE_JOIN, ROLE_AUTO, ROLE_DIRECT = 0, 1, 2, 3

DGRAM = b"SBL2"
D_HELLO, D_INFO, D_INTRO, D_GO, D_BYE, D_DATA, D_HANGUP = 1, 2, 3, 4, 5, 6, 7
D_DECLINE, D_GAMES_Q, D_GAMES = 8, 9, 10
D_LS_START, D_LS_IN, D_LS_BUNDLE, D_LS_END = 11, 12, 13, 14
D_ROOM, D_ROOM_REQ, D_ROOM_NO = 15, 16, 17
D_LS_HEALTH = 18            # the lockstep host to its seats: who it waits on (the browser companion shows it)
D_LS_MAP, D_LS_SEAT = 19, 20    # the host's ports now; the room's host asks the lockstep host to seat them
D_LS_SAVE = 21              # the lockstep host's shared save, in pieces, beside each LS_START
D_LT = 22                   # the link test: a Saturn's test packet, its reflection, or its offsets report
D_LS_STOP = 23              # the lockstep host: every console leaves the game at this frame (a switch or restart)
D_LS_EDGE = 25              # --sync edge: a seat's decided pads to every other helper (EdgeSession, #20)
D_NOTE = 24                 # a short text from a player's page to its room or the lobby (older helpers ignore it)
D_DISC = 26                 # the disc ids of the game our Saturn is on (DiscCheck; older helpers ignore it)
# INFO lobby flags
L_LOBBY, L_PRESENT, L_IDLE, L_LOADING, L_PLAIN, L_FULL = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
L_ROOMS = 0x40              # its Saturn's program shows rooms (an invite reaches it; else an invite is an ask)
L_LEFT = 0x80               # it left the lobby (offline, idle, Saturn off) but kept the link: shown nowhere, never invited
ABSENT_NEVER = 0xFFFF       # INFO absent seconds: its Saturn has not been on the helper call since it started
X_RETURNING = 0x01          # INFO's last byte: its Saturn left a game for the room (it also says L_LOADING)
X_EDGE = 0x04               # ... it takes --sync edge (#20): a lockstep host may then start an edge session
X_RECONNECTING = 0x02       # ... its Saturn's call dropped without a BYE while in a room: room and seat held LOAD_HOLD_S
HELLO_REPLY, HELLO_FIRST, HELLO_LAN = 0x01, 0x02, 0x04    # LAN: a lobby member announcing itself on the LAN
GO_REPLY = 0x01
BYE_HANGUP, BYE_STOPPING = 0, 1     # stopping: the helper means to come back, so keep it as a recent peer
BYE_KEEP = 2                # T_BYE from our Saturn: back to its menu on this call (CAP_KEEP_LINE); not a D_BYE reason
NO_HID = bytes(8)
NO_NONCE = bytes(8)
TOKEN_LEN = 32
HELLO_MAC = 16
TAG_LEN = 8                 # every datagram but HELLO: HMAC-SHA256 under the link's session key, truncated
REPLAY_WINDOW = 64
INTRO_WINDOW_S = 30.0       # the helper a find reached may introduce us to its players for this long
VOUCH_S = 30.0
PENDING_S = 30.0
# RFC 3526 group 14: first contact agrees the pair's token without sending it
DH_P = int("FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DDEF9519B3CD"
           "3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F2411"
           "7C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD961C62F356208552BB9ED52907"
           "7096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3BE39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6"
           "955817183995497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)
DH_LEN = 256
# Packets from an address with no link: malformed ones and failed MACs are strikes, counted per IP (any port);
# STRIKES_MAX in STRIKE_WINDOW_S and that IP is ignored for STRIKE_BLOCK_S, except for the addresses we know (a link, a
# recent one, a find, an introduction). A link's own datagrams never look at this (only the failure paths).
STRIKES_MAX, STRIKE_WINDOW_S, STRIKE_BLOCK_S = 5, 60.0, 600.0
STRIKE_ADDRS_MAX = 4096     # IPs tracked at once; full: down to 3/4 in one pass, the expired first, blocked ones last
# a refused HELLO's log line is held per (reason, IP) for REFUSED_LOG_S (an introduction's, INTRO_LOG_S); at most
# REFUSED_LOG_MAX held at once: full, the expired go first, then the least recently logged down to three quarters full
REFUSED_LOG_MAX, REFUSED_LOG_S, INTRO_LOG_S = 4096, 10.0, 300.0
DGRAM_ERROR_LOG_S = 10.0    # a datagram that raises is logged with its traceback at most this often

DEFAULT_UDP_PORT = 20011
LAN_PORTS = tuple(range(20011, 20020))     # where a LAN announce is broadcast: several helpers on one host
DEFAULT_ROOM = "-1"         # the server takes any 2-character number; a Saturn dial string can only give 00-99
DEFAULT_STUN = ("stun.l.google.com", 19302)
MATCH_URL = "https://saturn.dreampipe.net/match_service.php"
INFO_S = 1.0
LOSS_S = 15.0
HELLO_S = 0.5
CANDIDATE_S = 10.0
FIND_S = 120.0
STUN_S = 5.0
LOST_KEEP_S = 60.0
GONE_KEEP_S = 30.0
MAX_PEERS = 20
# first-contact Diffie-Hellman (one 2048-bit pow each): at most this many per IP (any port: a host of helpers, one per
# LAN port), and in all, per DH_WINDOW_S (in all: a full set of peers at once, and a few more)
DH_IP_MAX, DH_GLOBAL_MAX, DH_WINDOW_S = len(LAN_PORTS), MAX_PEERS + 4, 10.0
# LAN-lobby first contacts that make a candidate (it is said HELLO to every HELLO_S for CANDIDATE_S): at most one per
# LAN port from one IP (a host of helpers), and DH_GLOBAL_MAX in all, per LAN_CAND_WINDOW_S
LAN_CAND_IP_MAX, LAN_CAND_MAX, LAN_CAND_WINDOW_S = len(LAN_PORTS), DH_GLOBAL_MAX, CANDIDATE_S
# refused-HELLO lines per REFUSED_LOG_S in all, from any IPs (the rest counted in one line): a full set of peers refused
# at once is still each logged; a flood from rotating IPs writes at most this many lines per 10 s to the helper's disk
REFUSED_LINES_MAX = DH_GLOBAL_MAX
OLD_STATE_ROWS = 6          # STATE to a Saturn before version 5: one page, 6 x 20 bytes
STATE_PAGE = 5              # rows per STATE page to a lobby Saturn, with the trailer
PING_STEPS = (50, 120, 250, 500, 1000, 2000, 0xFFFE)    # a roster client's ping, ms: the step's top, held within
PING_HOLD = 0.3                                         # 30% (15 ms at least) of a step's edges
STUN_MAGIC = 0x2112A442
GO_RESEND_S = 0.5
DATA_CHUNK = 240            # 5 x (6 + 240) + 4 stays under one 1472-byte UDP payload
DATA_HISTORY = 5            # upstream's: each datagram resends the last 5 payloads, and goes twice
EARLY_MAX = 4096            # peer bytes held for our Saturn between START and its GO
DONE_KEEP = 4
REATTACH_QUIET_S = 1.0      # design 2: HELLO after this much Saturn silence may be a re-attach
HOLD_S = 0.15
HOLD_MAX = 192
GO_RETRY_S = 3.0
HELD_S = 150.0              # the H2H library redials for up to two minutes
RECENT_S = 3600.0           # a peer linked this recently is relinked without the matchmaker
RECENT_MAX = 16
RELINK_FAST_S, RELINK_SLOW_S, RELINK_FAST_FOR = 2.0, 10.0, 60.0
SAVE_S = 30.0
DISC_RESEND_S = 5.0         # D_DISC goes again this often beside INFO (the link does not resend)
DISC_WAIT_S = 120.0         # a room start's seats whose disc ids have not come by then are logged as not reported

NAME_RE = re.compile(r"[A-Z0-9 .!?_-]{1,12}")   # same rule as the daemon's front_door.Session
TITLE_MAX = 24

PICK_S = 120.0              # a pick is shown to peers this long unless our new disc says HELLO first
LAUNCH_DELAY_S = 0.5        # the Saturn reads PICK's answer before its core reloads
LAUNCH_RETRY_S = 0.5
LOBBY_RETURN_S = 3.0        # a game over (MiSTer): the lobby disc loads after this, past the game's own last words
LOBBY_PRODUCT = b"SB-LOBBY"  # the lobby disc's IP.BIN product number (lobby/mkdisc.py)
LAUNCH_WAIT_S = 15.0        # MiSTer_cmd has no reader while Main restarts for a core: ENXIO is retried this long
LOAD_SETTLE_S = 10.0        # a load_core that brings no new MiSTer_cmd by then is taken as failed
GAMES_RESCAN_S = 300.0
GAME_HERE, GAME_THEIRS, GAME_PLAYABLE, GAME_OTHER_VERSION = 0x01, 0x02, 0x04, 0x08
PICK_PUT_IN, PICK_LOADING, PICK_THIS_DISC, PICK_LOAD_IT = 0, 1, 2, 3     # OK arg to PICK
LOBBY_PICK = 0xFFFFFFFF     # PICK's game for "back to the lobby disc"
LOAD_OWN, LOAD_PARTNER = 1, 2   # LOAD: why the client is told to mount a game
LOAD_RETURN = 3                 # ... LOAD of LOBBY_PICK: it left a game; back to the menu that launched it (a Satiator)
MYG_CLEAR = 0x01                # MY_GAMES flags: forget the client's list
LD_FAILED = 1                   # LOADING status (0: started)
ONLINE_FOLDERS = ("aetheronlinegames", "online")    # only these folders (any case) under each Saturn games location are read
SECTOR, SECTOR_USER = 2352, 2048
PAYLOAD_FMT = ">4sIIHBB32s24s24s96s12sIII"     # mkdisc.py's, appended after the switchboard image
MISTER_CMD = "/dev/MiSTer_cmd"
MISTER_RBF = "_Console/SaturnNetLink"
# Main 260325's core picker opens in the last MGL's folder: /tmp left it on "No files!". A dot-file is not listed.
MGL_DIR, MGL_NAME = "/media/fat/_Console", ".sbhelper.mgl"
SATURN_ROOTS = ["/media/fat/games/Saturn", "/media/fat/Saturn", "/media/fat/cifs/games/Saturn",
                "/media/fat/cifs/Saturn"] + ["/media/usb%d%s/Saturn" % (n, sub) for n in range(6)
                                             for sub in ("/games", "")]

# The lobby (notes/design.md 3). The matchmaker is a community server: no poll faster than POLL_S.
POLL_S = 3.0
MM_GAP_S = 1.0              # least time between any two matchmaker requests from this helper
REWAIT_S = (300.0, 420.0)   # a waiter lasts about 15 minutes; renewing rarely is what protects stock waits
HEAL_S = (6.0, 12.0)        # a look that found nobody is tried once more: a member is unseen ~4 s after a pairing
LOOK_TRIES = 3              # a newcomer handed a dead helper's entry looks again
MERGE_S = (30.0, 45.0)      # a heal that met no helper outside our clique looks again then (doubling each step):
MERGE_STEPS = 3             # two cliques that each look complete merge long before the REWAIT_S refresh
LOOK_RETRY_S = 4.5          # a lobby member is unseen for up to POLL_S + MM_GAP_S after it was paired
IDLE_S = 120.0
IDLE_LEAVE_S = 600.0
GONE_LEAVE_S = 120.0        # the Saturn has not been back on the helper call for this long
PRESENT_S = 4.0             # a Saturn in control mode that sends nothing for this long is not in the switchboard
BYE_LINGER_S = 5.0          # after the Saturn's BYE its hang-up, not our close, ends a DreamPi's session
LOADING_DROP_S = 3.0        # silent this long after LOADING: it is booting the disc, and a real modem's line is gone
KEEP_BYTES_WIN_S = 0.1      # --debug-keep-line-bytes: bytes this close to a line's first share its log line
KEEP_BYTES_LINE = 64        # bytes shown in hex per line
KEEP_BYTES_MAX = 4096       # bytes shown in hex per keep-line wait; the rest are counted
LOAD_HOLD_S = 240.0         # a Saturn that said LOADING keeps its room, seat and start this long while it calls back in
RECONNECT_SAY_S = 8.0       # a held Saturn is said to be reconnecting only once silent this long (PRESENT_S and a margin)
HOUSE_BLOCK_S = 150.0       # a household member whose Saturn left this recently may be in a stock wait (120 s)
WANT_S = 300.0              # a picked game waits this long for both systems to load it
DECLINED_S = 10.0
MESH_RETRY_S = 30.0
MESH_SETTLE_S = 2.0
LAN_FAST_S, LAN_SLOW_S, LAN_FAST_FOR = 5.0, 60.0, 60.0
LAN_HELLO_S, LAN_HELLO_ROUNDS = 2.0, 5      # an introduction's LAN copy: a broadcast, so slow and few
LAN_HELLO_TARGETS = 2       # introductions sending it at once
LAN_HELLO_MAX = 15          # rounds per public port until one of its introductions links (carrier NAT, isolation)
GAMES_ASK_S = 3.0
GAMES_ROWS = 40             # entries per D_GAMES datagram

# lockstep sessions (patches/bomberman): every console is fed the same pads each frame
LS_MAGIC = 0x4C53           # START's seed is LS_MAGIC << 16 | seats << 8 | wire when master is LS_MASTER
LS_MASTER = 2
LS_TRANSPORT = 12           # a transport game's slot (Aether's WarCraft II port): its own protocol bytes, never a pad
LS_WIDTHS = (1, 2, LS_TRANSPORT)   # bytes per pad, which is also the wire version in START's seed
LS_SEATS_MAX = 12           # two six-player multitaps
LS_DELAY = 4                # input delay in frames (a pad sampled at run n is played at run n + delay)
LS_QUEUE = 8                # bundles the Saturn can hold: never more than LS_QUEUE - 1 sent ahead of its run
LS_QUEUE2 = 32              # a hook whose packets start A6 holds 32 and takes spans (LS_SPAN)
LS_UPSYNC2 = 0xA6
LS_UPSYNC3 = 0xA4           # a hook that took LS_RATE: A6's packet plus LEAD before the check
LS_RATE = 0xA8              # how often the hook sends: A8, frame low byte, runs (1 or LS_UPK), check; older hooks ignore it
LS_RESET = 0xA9             # the hook resets the console (SMPC SYSRES): A9, 52, 53, check; only to a hook whose LEAD has 40
LS_LEAD_RESET = 0x40        # LEAD: the hook takes LS_RESET
LS_LEAD_LEAVE = 0x80        # LEAD: this packet's pad is A+B+C+Start: our player leaves the game (we idle the pad)
LS_LEAVE_HOLD_S = 8.0       # a leave acts on its release, or this long after the press (a console in a wait shows none)
LS_END_SWITCH = 2           # LS_END reason: the host switches the room's game; every console leaves at the stop frame
LS_STOP_S = 8.0             # the host waits this long for every console to reach the stop frame, then ends anyway
LS_RATE_S = 0.5             # ... sent this often until the hook's LEAD says it took it
LS_RATE_TRIES = 8           # a v2 hook that never answers with A4 may be an older one: then ask only every LS_RATE_SLOW_S
LS_RATE_SLOW_S = 5.0        # (a RATE lost to the FIFO while the game boots would otherwise leave A6 for the session)
LS_LEAD_NONE = 31           # LEAD: fewest bundles the hook held at a step since its last packet (low 5 bits; 31: none)
LS_LEAD_EVERY = 0x20        # LEAD: it sends every run
LS_FAST_RTT = 0.3           # a round trip this short once (a 14400 line, not 2400): room for a packet every run
LS_SLOW_RTT = 0.6           # sending every run, a round trip past this is a line it fills: back to rare for the session
LS_SPAN = 0xA7              # bundles equal to the last one: A7, frame low byte, count, check
LS_PROBE_S = 2.0            # a span of 0 asks the hook for v2 (A6) this often until it does; an older hook ignores it
LS_FIELD_S = 1 / 60.0
LS_BURST = 12               # an A5 hook: bytes earned per packet from the Saturn (one run); its FIFO is read each field
LS_BURST_MAX = 24           # ... packets that arrive together have each let the Saturn read its FIFO
LS_FIFO = 16                # an A6/A4 hook reads its 16-byte FIFO once a field and a 14400 modem hands it 24 bytes a
LS_FIFO_WIN_S = 1.5 / 60    # field: never more than LS_FIFO bytes in any window this long (a field and send jitter)
LS_FIFO_WIN2_S = 1.35 / 60  # ... read at both VBlank edges (LS_CAP_READ2): the longer gap, 0.85 field, and that jitter
LS_LOAD_S = 0.1             # an A4 hook silent its gap (a run, or LS_UPK if rare) and this long after a packet that was
LS_LOAD_FPS = 20.0          # no wait is loading (no FIFO read): no more than LS_FIFO bytes after that packet (#38); the
                            # gap is at the game's measured pace, or this one's before it is measured
LS_LOST_S = 3.0             # a seat's helper silent this long on the session plays on as an idle pad
LS_QUIET_S = 1.5            # our Saturn, whose hook says it is alive every few fields, silent this long: it was reset
LS_HELD_UP_S = 1.0          # a tick this long after the last: this process was held up (a loaded machine), and no
                            # silence is counted over that time (our Saturn's, the seats' helpers')
LS_QUIET_WAIT_S = 6.0       # ... unless its last packet said it waits for a bundle (it repeats that only every ~2 s)
LS_START_BIT = 0x08         # START in a pad's first byte (1 byte: the game's high byte; 2 bytes: R L D U St A C B)
TITLE_START = ("SATURN BOMBERMAN", "FIGHTERS MEGAMIX", "DIE HARD ARCADE", "DEATH TANK ZWEI",   # title waits for START
               "WINTER HEAT", "RADIANT SILVERGUN",
               "FIGHTING VIPERS", "VIRTUA FIGHTER 2", "STREET FIGHTER ALPHA")
LS_REDUNDANT = 8            # frames repeated in each D_LS_IN / D_LS_BUNDLE (UDP loss)
LS_RESEND_S = 0.05
LS_NAK_S = 0.4              # a bundle sent this long ago and still asked for was lost, not in flight
LS_NAK_RTTS = 2.5           # ... or this many measured round trips, when that is longer (a modem line)
LS_DELAY_MARGIN = 3         # frames a seat asks for past its measured round trip, once its Saturn has waited
LS_RTT_STALE_S = 10.0       # a wait this long after the last: the round trip restarts from the lower of the two
LS_SPIKE_X = 1.5            # a wait's round trip past this many times the line's is a spike ...
LS_SPIKE_S = 1.0            # ... until waits that slow have gone on this long (gaps under it): then the line is slow
LS_LOOP_RUNS = 600          # a seat's loop: its last this many bundles' times from its pad in to the bundle back ...
LS_LOOP_Q = 0.95            # ... this share of them, plus its modem's round trip
LS_DELAY_MIN = 2
LS_LOWER_RUNS = 300         # runs of every console's LEAD the host watches before it lowers the delay
LS_LOWER_SPARE = 1          # bundles past the one it plays that the fewest-held console keeps after a lowering
LS_LOWER_BACKOFF_S = (10.0, 80.0)  # no lowering this long after one was put back; doubles, and resets once one held
LS_PACE_STALLS = 0.02       # stalled on at most this share of the last LS_LOWER_RUNS runs: the console sets the pace;
                            # one that stalls more beside it is faster than the session and does not move the delay ...
LS_PACE_LAST = 0.5          # ... unless the host waited on its pad (the last one in) on this share of its stalls or
                            # more: then its stalls are its own line's (a delay under its loop), and it sets the pace too
LS_PACE_LAST_KEEP = 1.0     # one counted faster stays so until the host waits on it on this share of its stalls: at its
                            # floor (its loop) a faster console is late, and last in, on its loop's tail (#34)
LS_FLOOR_RUNS = 1800        # a console's ask (its loop) is a floor under any lowering until this many runs after the
                            # wait it was measured on (an ask is only remeasured on a wait: a slow spell's must lapse)
LS_SLOW_SAMPLES = 3         # round trips in a row past LS_SLOW_RTT before a line counts as slow (one is a host stall)
LS_FAST_SAMPLES = 5         # ... and in a row under LS_FAST_RTT before it counts as fast again
DM_ADAPTIVE, DM_FIXED, DM_BREAKS = 0, 1, 2   # the room's input delay mode, which only the lockstep host acts on
DELAY_MODES = ("adaptive", "fixed", "breaks")
LS_FIX_MIN_S, LS_FIX_MAX_S = 10.0, 60.0     # fixed: measured at least / at most this long from bundle 0, then frozen
LS_BREAK_RUNS = 60          # breaks: a change waits for this many bundles in a row equal to the last, or a sync point
LS_UPK = 5                  # a v2 hook sends an unchanged pad every LS_UPK runs: the host learns it that much later
LS_START_S = 0.5
LS_KEEP = 256               # bundles kept for go-back and late seats
LS_REPORT_S = 10.0
EDGE_STALL_S = 2.0          # --sync edge: a release that waits this long says which frame and seats
EDGE_DROP_LOG_S = 10.0      # ... a D_LS_EDGE _on_edge drops: logged at most this often per sender, the rest counted
LS_DIGEST_EVERY = 600       # frames: each helper logs a digest of every bundle so far, to compare across seats
EDGE_Q = 0.995              # --sync edge (#20): the delay is this quantile of a press's whole path (R11, A2)
EDGE_FIELD_S = 1 / 59.825   # ... in the Saturn's measured fields (S0FF11EF: ~1,916 ppm slow of the nominal 59.94 Hz)
EDGE_WINDOW_S = 60.0        # ... over the last this many seconds, re-evaluated this often
EDGE_AHEAD = 60             # ... a change lands this many runs past the run it was decided at (every helper hears it)
EDGE_LOWER_QUIET = 300      # ... a lowering, one field at a time, only this many runs after the last raise
EDGE_BIN_S = 0.001          # ... the path's legs are summed as histograms this fine
EDGE_SEAT_CAP = 2           # ... no seat's delay more than this over the median seat's (R11 15:32Z)
EDGE_MIN_SAMPLES = 30       # ... a seat's budget is unknown (its delay kept) with fewer modem round trips in the window
EDGE_LOWER_SAMPLES = 200    # ... and asks no lowering with fewer than this (1 / (1 - EDGE_Q): a thinner tail understates)
EDGE_DELAY_MAX = 60         # ... a schedule entry's delay, at most (a session file's cap)
EDGE_DROP = 0xFF            # ... a schedule entry's delay: its seat plays as an idle pad from the entry's frame
EDGE_NO_BUDGET = 0xFFFF     # ... D_LS_EDGE's budget: not known
LS_STALL, LS_VALID = 0x80, 0x40     # up-packet info bits; aux in the low 6 bits, by run % 4
LS_AUX = ("hash", "stalls", "drops", "rx_bad")
LS_CAP_PARTS = 0x01         # info without LS_VALID (a wait's packets): the hook's check comes in parts (lsnet LS_PARTS)
LS_CAP_READ2 = 0x02         # ... the hook reads its FIFO twice a field (lsnet LS_READ2): its window is LS_FIFO_WIN2_S
LS_PARTS = ("state", "fpf", "fields", "cd")     # ... the check at run r is part (r >> 2) & 3
LS_CAP_PROBE = 0x04         # ... and run % 8 == 6 carries its lag probe's age, not drops (lsnet LS_LAG_PROBE builds)
LS_HINTS = ("cd",)          # parts that may differ in a game that has not split: counted apart, never a desync
LS_SYNC = {1: 0xFF, 2: 0xFFFF, LS_TRANSPORT: (1 << 96) - 1}  # a pad no D-pad can press: the console waits at one of
                                                             # its game's sync points (a transport hook sends none)
LS_LEAVE_PAD = {1: 0x0F, 2: 0x0F00}  # Start A C B: our player's leave (lsnet LS_LEAVE)
LS_ABSENT = {1: 0xFE, 2: 0xFFFE, LS_TRANSPORT: (1 << 96) - 2}    # no console in this seat at the start: no pad
LS_SESSION_FILE = "sbhelper_session.json"
STATUS_FILE = "sbhelper_status.json"   # idle / in call / in game, for the service's updater
START_LOAD_S = 60.0         # a room's host is asked what to do about the consoles not loaded by then
START_EXPIRE_S = 300.0      # a room's start that never reaches play is cancelled
START_COUNT_S = 5.0         # a room's Start counts down this long before the load starts, whoever hosts
LS_PENDING_S = 20.0         # a START our Saturn never took: the session ends (counted from its last save frame, #20)
LS_SAVE_START_S = 150.0     # ... nor GOt to while its save went up and came down: the session ends. VF2's 11,468 bytes
                            # took 24 s up over a 14,400-baud modem (2.1 ms a byte); SAVE_MAX both ways is 52 s, and
                            # with LS_PENDING_S after it 72 s: this is twice that
LS_BOOT_RETRY_S = 30.0      # our Saturn said GO and its game sent no run in this long: load its disc again, once
LS_NO_SHOW_S = 90.0         # host: a seat with no first run whose console showed no life this long plays as an idle pad
LS_HEALTH_S = 2.0
LS_UNKNOWN = 0xFFFF
SAVE_MAX = 36 + 0x3000     # a disc's shared save (SBL BupDir, 36 bytes, then the data); the switchboard's g_save
SAVE_PIECE = 100            # bytes of it per SAVE frame to the Saturn: a disc's sbc_save_get keeps no more (sbc.c)
SAVE_PIECE_MAX = 126 - 5    # ... or what its SAVE? asks for, up to a frame's body (sbframe.h SB_MAX_BODY) less SAVE's head
LS_SAVE_PIECE = 512         # per D_LS_SAVE datagram
LS_NO_SAVE = 0xFFFF         # LS_START: this host has no shared save for the session

# rooms (notes/design.md, Rooms): the host's helper holds the room and sends it to every linked peer
ROOM_S = 2.0
ROOM_LOST_S = 10.0          # a room not heard of this long: its host is gone (members choose the next one)
ROOM_MEMBERS = 16
ROOM_SEATS_MAX = 12         # every room: two six-player multitaps; seats past the game's count sit out
ROOM_OVER_S = 2.0           # a room's lockstep host seen out of its session this long: the game is over
ROOM_NOTE_S = 10.0
NEWS_S = 15.0               # what just happened in our room ("R11 left - BOT6 is host now") shows this long
NEWS_MAX = 40
ROOM_PAGE = 6               # ROOM rows per frame
AETHER_TITLE = "AETHER"     # the HELLO title of Aether's menu, which reads the pings before it says CAP_PINGS
ROOM_PINGS = 12             # members whose ping the first ROOM page carries: room left there for a row
K_RELAY, K_LOCKSTEP = 1, 2
# seats by title (any title containing the key); every other game: two seats through the relay
ROOM_GAMES = (("SATURN BOMBERMAN", 10, K_LOCKSTEP, 1, 6), ("GUARDIAN HEROES", 6, K_LOCKSTEP, 2, 6),
              ("FIGHTERS MEGAMIX", 2, K_LOCKSTEP, 2, 6), ("DIE HARD ARCADE", 2, K_LOCKSTEP, 2, 6),
              ("DEATH TANK ZWEI", 7, K_LOCKSTEP, 2, 6), ("WINTER HEAT", 4, K_LOCKSTEP, 2, 6),
              ("FIGHTING VIPERS", 2, K_LOCKSTEP, 2, 6), ("VIRTUA FIGHTER 2", 2, K_LOCKSTEP, 2, 6),
              ("KERIOTOSSE", 4, K_LOCKSTEP, 2, 6),
              ("WARCRAFT II", 2, K_LOCKSTEP, LS_TRANSPORT, 6),   # a transport slot, not a pad
              ("GUNGRIFFON II 2P", 2, K_LOCKSTEP, 2, 6),  # Aether's; G5's own title is the relay disc
              ("THREE DIRTY DWARVES", 3, K_LOCKSTEP, 2, 6),
              ("RADIANT SILVERGUN", 2, K_LOCKSTEP, 2, 6),
              ("BATSUGUN", 2, K_LOCKSTEP, 2, 6), ("BATTLE GAREGGA", 2, K_LOCKSTEP, 2, 6),
              ("GUARDIAN FORCE", 2, K_LOCKSTEP, 2, 6),
              ("DODONPACHI", 2, K_LOCKSTEP, 2, 6),
              ("FIRE PRO WRESTLING S", 6, K_LOCKSTEP, 2, 6),  # the six-player tap, one player per console
              ("THE LEGEND OF OASIS", 2, K_LOCKSTEP, 2, 6),
              ("CHO ANIKI", 2, K_LOCKSTEP, 2, 6),
              ("COTTON BOOMERANG", 2, K_LOCKSTEP, 2, 6),
              ("STREET FIGHTER ALPHA", 2, K_LOCKSTEP, 2, 6))
# input delay a game always plays at from its first frame, whatever the room's mode (games.json fixed_delay)
ROOM_FIXED_DELAY = {"WINTER HEAT": 7}
# LS_NO_SHOW_S for a game whose console is silent on the line longer than that before its first run (keyed as above)
ROOM_NO_SHOW_S = {"GUARDIAN HEROES": 180.0}     # its ~2 minute intro movie plays unless its player presses Start
# the lockstep discs by match id (games.json; test_manifest keeps them equal)
ROOM_GAME_IDS = {0x20EB4DDD: "SATURN BOMBERMAN", 0xE7558C56: "GUARDIAN HEROES", 0x99C1ECA1: "FIGHTERS MEGAMIX",
                 0xFE60B651: "DIE HARD ARCADE", 0xF3088D4F: "DEATH TANK ZWEI", 0x5AD43FB7: "WINTER HEAT",
                 0xC1D6678E: "KERIOTOSSE", 0x0B92CDD7: "WARCRAFT II",
                 0x402C9A54: "BATSUGUN", 0x3E7A892F: "BATTLE GAREGGA",
                 0x0630E1E1: "GUARDIAN FORCE",
                 0xA278D664: "DODONPACHI",
                 0x0C542E8C: "FIGHTING VIPERS", 0x6D6A0788: "VIRTUA FIGHTER 2", 0xD9B290D9: "RADIANT SILVERGUN",
                 0x427EBFAF: "FIRE PRO WRESTLING S", 0x9CC23CB8: "THREE DIRTY DWARVES",
                 0xE4225CD8: "THE LEGEND OF OASIS",
                 0x11659EE9: "CHO ANIKI", 0x1CD04323: "COTTON BOOMERANG", 0xE074E35A: "STREET FIGHTER ALPHA"}
# titles a relay disc also carries (the XBAND builds'): these games are known by their match id alone
ROOM_ID_ONLY = ("DIE HARD ARCADE", "WINTER HEAT", "KERIOTOSSE", "WARCRAFT II", "THREE DIRTY DWARVES")
REQ_WAIT_S = 30.0           # a seat request the host has not answered is withdrawn and the guest told
RF_PRIVATE, RF_PLAYING, RF_MINE, RF_HOST, RF_INVITED, RF_CLOSED = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
M_NO_GAME, M_HOST, M_WANTS, M_DETACHED, M_LOST, M_OLD = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
M_LOADING, M_LOADED = 0x40, 0x80   # in the room's start: not on the game's disc yet / there
SEAT_NONE, SEAT_INVITED = 0xFF, 0xFE
RO_CREATE, RO_JOIN, RO_LEAVE, RO_INVITE, RO_ANSWER, RO_GAME = 1, 2, 3, 4, 5, 6
RO_PRIVATE, RO_SEAT, RO_REQUEST, RO_GRANT, RO_START, RO_DECIDE = 7, 8, 9, 10, 11, 12
RO_END, RO_KICK = 13, 14
RO_SWITCH = 15              # b: the game everyone switches to (0: restart the room's game)
RO_DELAY = 16               # a: the input delay mode (DM_*)
RO_WAIT, RO_UNWAIT = 17, 18  # a member not in a game seat joins / leaves the wait line
RO_READY, RO_UNREADY = 19, 20   # a member says it is ready (or not) for the next game; it only shows
DEC_GO, DEC_WAIT, DEC_CANCEL = 1, 2, 3     # RO_DECIDE: consoles that did not load
PH_IDLE, PH_LOADING, PH_WAITING, PH_PLAYING = 0, 1, 2, 3   # a room's start: none, loading, the host decides, playing
RQ_JOIN, RQ_LEAVE, RQ_TAKE, RQ_DETACH, RQ_REQUEST, RQ_DECLINE = 1, 2, 3, 4, 5, 6
RQ_WAIT, RQ_UNWAIT = 7, 8
RQ_READY, RQ_UNREADY = 9, 10


log = logging.getLogger("sbhelper")


def crc16(data, crc=0xFFFF):
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection."""
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def encode(ftype, seq, body=b""):
    raw = bytes([len(body) + 2, ftype, seq & 0xFF]) + bytes(body)
    if not MIN_LEN <= raw[0] <= MAX_LEN:
        raise ValueError("body too long")
    c = crc16(raw)
    out = bytearray([SYNC])
    for b in raw + bytes([c >> 8, c & 0xFF]):
        if b in STUFFED:
            out += bytes([ESC, b ^ 0x20])
        else:
            out.append(b)
    return bytes(out)


class Decoder:
    """Stream to frames. A5 starts a frame anywhere; a raw 2B or a bad escape ends one."""

    def __init__(self):
        self.buf = None
        self.esc = False
        self.plus_run = 0
        self.stats = dict(frames=0, bad_crc=0, bad_len=0, aborted=0, garbage=0, escapes=0)

    def _abort(self):
        self.stats["aborted"] += 1
        self.buf = None
        self.esc = False

    def feed(self, data):
        out = []
        for b in data:
            if b == SYNC:
                if self.buf:
                    self._abort()
                self.buf = bytearray()
                self.esc = False
                self.plus_run = 0
                continue
            if self.buf is None:
                self.stats["garbage"] += 1
                self.plus_run = self.plus_run + 1 if b == PLUS else 0
                if self.plus_run == 3:
                    self.stats["escapes"] += 1
                    log.info("+++ from the Saturn (a hang-up follows)")
                continue
            if b == PLUS:
                self._abort()
                self.plus_run = 1
                continue
            if self.esc:
                self.esc = False
                b ^= 0x20
                if b not in STUFFED:
                    self._abort()
                    continue
            elif b == ESC:
                self.esc = True
                continue
            self.buf.append(b)
            if len(self.buf) == 1 and not MIN_LEN <= b <= MAX_LEN:
                self.stats["bad_len"] += 1
                self.buf = None
                continue
            if len(self.buf) == self.buf[0] + 3:
                raw, self.buf = bytes(self.buf), None
                if crc16(raw[:-2]) != (raw[-2] << 8 | raw[-1]):
                    self.stats["bad_crc"] += 1
                    continue
                self.stats["frames"] += 1
                out.append((raw[1], raw[2], raw[3:-2]))
        return out


IGR_DIAG_RE = re.compile(rb"IGR([123])((?: [0-9A-F]{8}){4,5}) ([0-9A-F]{2})\r\n")
IGR_GUARD, IGR_SEAL, IGR_FLD = 0x060003C0, 0xFFFFFFA5, 0x00200000
IGR_WHY = {0: "kept", 1: "not kept: no guard", 2: "not kept: the seal is broken"}


class IgrDiag:
    """The Saturn's in-game-reset reports (patches/common/igrdiag.h), raw text in any mode: IGR1 the switchboard at its
    start, IGR2 its launch, IGR3 the hook at a leave. feed() returns each checked report as one log line."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out, end = [], 0
        for m in IGR_DIAG_RE.finditer(self.buf):
            end = m.end()
            line = igr_diag_line(m)
            if line:
                out.append(line)
        del self.buf[:end]
        if len(self.buf) > 128:
            del self.buf[:-64]
        return out


def igr_diag_line(m):
    """'IGR diag: ...' for a matched report, or None if its check fails or its kind has the wrong count."""
    head = m.group(0)[:-5]
    if sum(head) & 0xFF != int(m.group(3), 16):
        return None
    kind, v = int(m.group(1)), [int(x, 16) for x in m.group(2).split()]
    if len(v) != (5 if kind == 1 else 4):
        return None

    def guard(w):
        return "%08X (%s)" % (w, "guard" if w == IGR_GUARD else "NOT the guard")

    def seal(s):
        return "%08X (%s)" % (s, "sealed" if s == IGR_SEAL else "BROKEN")

    if kind == 1:
        front, why = v[4] >> 8, v[4] & 0xFF
        return "IGR diag: start front=%s execdmp=%s stub sum=%s first=%08X last=%08X -> %s" % (
            {0: "default", 1: "aether"}.get(front, "%X" % front), guard(v[0]), seal(v[1]), v[2], v[3],
            IGR_WHY.get(why, "why %X" % why))
    if kind == 2:
        cell = "igr_restore_ptr" if v[0] == v[2] else "FLD_KNL" if v[0] == IGR_FLD else "OTHER"
        return "IGR diag: launch cell=%08X (%s; igr_restore_ptr=%08X) execdmp=%s copy sum=%s" % (
            v[0], cell, v[2], guard(v[1]), seal(v[3]))
    return "IGR diag: leave execdmp=%s stub sum=%s first=%08X last=%08X" % (guard(v[0]), seal(v[1]), v[2], v[3])


def _lenstr(body, off, limit):
    """(bytes, next offset) for a len+bytes field, or (None, off) if it does not fit."""
    if off >= len(body) or body[off] > limit or off + 1 + body[off] > len(body):
        return None, off
    n = body[off]
    return bytes(body[off + 1:off + 1 + n]), off + 1 + n


def _pack_str(s, limit):
    b = s.encode("ascii", "replace")[:limit]
    return bytes([len(b)]) + b


def _ascii(raw):
    return raw.decode("ascii", "replace")


def _mac(key, *parts):
    return hmac.new(key, b"".join(parts), hashlib.sha256).digest()


def _private(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def ip12(ip):
    """The matchmaker's address form: 10.0.0.22 -> 010000000022."""
    return "".join(x.zfill(3) for x in ip.split("."))


def ip_from12(s):
    return ".".join(str(int(s[i:i + 3])) for i in range(0, 12, 3))


# ---- STUN binding (RFC 5389), sent from the link socket so the mapping is the one peers reach ----

def stun_request(txid):
    return struct.pack(">HHI", 0x0001, 0, STUN_MAGIC) + txid


def stun_parse(data):
    """(txid, (ip, port)) for a binding success response, else None."""
    if len(data) < 20:
        return None
    mtype, mlen, cookie = struct.unpack(">HHI", data[:8])
    if mtype != 0x0101 or cookie != STUN_MAGIC or 20 + mlen > len(data):
        return None
    txid, off, mapped = data[8:20], 20, None
    while off + 4 <= 20 + mlen:
        at, al = struct.unpack(">HH", data[off:off + 4])
        val = data[off + 4:off + 4 + al]
        if at == 0x0020 and len(val) >= 8 and val[1] == 1:
            port = struct.unpack(">H", val[2:4])[0] ^ (STUN_MAGIC >> 16)
            ip = bytes(a ^ b for a, b in zip(val[4:8], struct.pack(">I", STUN_MAGIC)))
            return txid, (socket.inet_ntoa(ip), port)
        if at == 0x0001 and len(val) >= 8 and val[1] == 1:
            mapped = (socket.inet_ntoa(val[4:8]), struct.unpack(">H", val[2:4])[0])
        off += 4 + ((al + 3) & ~3)
    return (txid, mapped) if mapped else None


# ---- matchmaker clients: saturn.dreampipe.net through netlink.py, or a URL speaking the same API ----

class NetlinkMatchmaker:
    """Calls the installed netlink.py's own register/get_status/get_match/timed_out."""

    def __init__(self, netlink_dir=None):
        if netlink_dir:
            sys.path.insert(0, netlink_dir)
            sys.path.append(os.path.join(netlink_dir, "pylib"))
        import netlink
        self.N = netlink.Netlink
        self.shim = types.SimpleNamespace(logger=logging.getLogger("sbhelper.netlink"))
        log.info("matchmaker: netlink.py from %s", os.path.dirname(os.path.abspath(netlink.__file__)))

    def wait(self, room, ip, port):
        return bool(self.N.register(self.shim, room, ip12(ip), port))

    def status(self, room, ip):
        ok, opp = self.N.get_status(self.shim, room, ip12(ip))
        return opp if ok else None

    def match(self, room, ip, port):
        ok, opp = self.N.get_match(self.shim, room, ip12(ip), port)
        return opp if ok else None

    def timeout(self, room, ip):
        self.N.timed_out(self.shim, room, ip12(ip))


class HttpMatchmaker:
    """The same match_service.php requests by URL, stdlib only (a host whose netlink.py cannot import, tests)."""

    KEY = "mySuperSecretSaturnKey1234"
    # netlink.py's header; saturn.dreampipe.net answers urllib's default User-Agent with 406
    UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"

    def __init__(self, url=MATCH_URL):
        self.url = url

    def _get(self, **params):
        import json
        import urllib.parse
        import urllib.request
        params["key"] = self.KEY
        req = urllib.request.Request(self.url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": self.UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
        return json.loads(data.decode() or "{}") if data else {}

    def _opp(self, r, want):
        if r.get("status") != want:
            return None
        addr, port = r["opponent ip_address"]
        return ip_from12(addr), int(port)

    def wait(self, room, ip, port):
        r = self._get(action="wait", gameID=room, client_ip=ip12(ip), port=port)
        return r.get("status") == "waiting for a match"

    def status(self, room, ip):
        return self._opp(self._get(action="status", gameID=room, client_ip=ip12(ip)), "matched")

    def match(self, room, ip, port):
        return self._opp(self._get(action="match", gameID=room, client_ip=ip12(ip), port=port), "found opponent")

    def timeout(self, room, ip):
        self._get(action="timeout", gameID=room, client_ip=ip12(ip))


def default_matchmaker(netlink_dir=None):
    """netlink.py's own client where it imports (the MiSTer); else the same requests by URL (a DreamPi, whose
    netlink.py runs under Python 2 and whose Python 3 has no requests)."""
    try:
        return NetlinkMatchmaker(netlink_dir)
    except ImportError as e:
        log.info("matchmaker: netlink.py unusable here (%s); calling %s directly", e, MATCH_URL)
        return HttpMatchmaker(MATCH_URL)


# ---- the peer link layer ----

class Peer:
    def __init__(self, idx, hid, addr, now, token):
        self.idx, self.hid, self.addr = idx, hid, addr
        self.token = token              # the pair's secret: agreed at first contact or vouched for in an introduction
        self.sess = None                # this link's key, from the token and both HELLO nonces
        self.sess_nonces = None         # (theirs, mine) of the handshake that made it
        self.tx_ctr = self.rx_max = self.rx_mask = 0
        self.played = False             # a game has run between us (both chose, both relayed)
        self.found = False              # first contact through our find: may introduce, and be introduced
        self.intro_due = False
        self.vouched_by = None
        self.state = "linked"           # linked, lost, gone
        self.name, self.game, self.title, self.where = "", 0, "", W_CONNECTING
        self.pick = 0                   # the disc its player picked and is switching to
        self.ver = 0
        self.last_rx = self.since = now
        self.gen = 0                    # the find that made this link
        self.next_info = now
        self.ext_port = 0
        self.ready_for = set()          # helper ids this peer chose to start its game with
        self.epoch = 0
        self.partner = NO_HID
        self.go = None                  # its last GO: (game, its epoch, our epoch as it saw it, nonce)
        self.lflags = 0                 # INFO lobby flags (L_*); 0 from a helper before version 6
        self.xflags = 0                 # INFO's last byte (X_*); 0 from an older helper
        self.absent = ABSENT_NEVER      # seconds since its Saturn left the helper call
        self.ext_ip = None              # its public address as its STUN saw it: equal to ours is one household
        self.ask = None                 # the helper id it asked to play (or accepted)
        self.want, self.want_t = 0, 0   # the game it picked to start with its partner, and that pick's clock
        self.members = None             # helper ids it is linked to, or None before version 6
        self.games = None               # {id: title} of its online folder; None: unknown or a plain Saturn
        self.games_gen = self.games_have = None
        self.games_part = {}
        self.games_asked = 0.0
        self.declined_until = 0.0       # it declined our ask: shown this long
        self.hide_ask = False           # we declined its ask: not shown again until it asks anew
        self.rtt = None                 # the round trip to its helper, s, smoothed; None: not measured
        self.rtt_samples = collections.deque(maxlen=64)     # (when, s) each one unsmoothed, for --sync edge
        self.ping_step = None           # PING_STEPS index a roster client is shown
        self.echo, self.echo_at = 0, 0.0    # its last INFO stamp (ms), and when it came: echoed in our next INFO
        self.disc = None                # its D_DISC: (game, its Saturn's ids, its disc file's); None: none yet
        self.disc_sent = None           # (our disc, when) last sent to it

    def label(self):
        return "%s#%d(%s %s:%d)" % (self.name or "?", self.idx, self.hid.hex()[:8], self.addr[0], self.addr[1])


class Patch:
    """One game relayed between our Saturn and one peer; pending until our Saturn's GO."""

    def __init__(self, hid, idx, name, game, master, seed, pid, my_go):
        self.hid, self.idx, self.name, self.game = hid, idx, name, game
        self.master, self.seed, self.pid, self.my_go = master, seed, pid, my_go
        self.active = False
        self.early = bytearray()
        self.tx_seq = 0
        self.hist = collections.deque(maxlen=DATA_HISTORY)
        self.rx_next = 0
        self.tx_bytes = self.rx_bytes = self.lost = self.late = self.dropped = 0
        self.late_logged = 0
        self.last_late = 0.0
        self.theirs = 0
        self.held_since = None          # our Saturn's call dropped mid-game; waiting for the game to call back
        self.drops = self.peer_drops = self.resumes = 0
        self.lost_drop = False          # we dropped our call because the link went silent: the peer did too
        self.peer_joined = False        # its INFO has said it plays this game with us
        self.peer_left = False          # ... and then that it does not

    def summary(self):
        return "sent %d B, received %d B, %d payloads lost, %d B after it ended, %d B dropped" % (
            self.tx_bytes, self.rx_bytes, self.lost, self.late, self.dropped)


class Find:
    def __init__(self, room, role, gen):
        self.room, self.role, self.gen = room, role, gen
        self.stop = threading.Event()
        self.thread = None


class Candidate:
    def __init__(self, addr, now, lan_target=0, lobby=False):
        self.addr, self.deadline, self.next_hello = addr, now + CANDIDATE_S, now
        self.lan_target = lan_target    # peer's external port: also broadcast HELLO on the LAN
        self.lobby = lobby              # the lobby's matchmaker gave it, not a FIND
        self.n = os.urandom(8)


class Handshake:
    """Our side of a HELLO exchange with one helper id. A nonce is used for one session only."""

    def __init__(self, key, n=None, pub=None, vouch=None, until=None):
        self.key, self.n, self.pub, self.vouch, self.until = key, n or os.urandom(8), pub, vouch, until
        self.lan = False

    def pending(self):
        return self.pub is not None or self.vouch is not None


class Vouch:
    """An introduction: a helper we trust says the holder of token will HELLO us (and we it, at addr)."""

    def __init__(self, token, addr, name, by, now):
        self.token, self.addr, self.name, self.by = token, addr, name, by
        self.until, self.next_hello, self.n, self.hid = now + VOUCH_S, now, os.urandom(8), None
        self.lan_next, self.lan_rounds = now, 0


class Links:
    """Peer links on one UDP socket; driven by the Server's loop (tick + on_readable)."""

    debug_remote = False                # --debug-remote: ctl may hold our Saturn's pad in a lockstep game

    def __init__(self, port=DEFAULT_UDP_PORT, host="0.0.0.0", room=DEFAULT_ROOM, matchmaker=None,
                 stun=DEFAULT_STUN, clock=time.monotonic, broadcast_ports=(DEFAULT_UDP_PORT,), state_file=None,
                 wall=time.time, lobby=False, udp=None, mm_sync=False):
        self.clock = clock
        self.wall = wall
        if udp is None:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            udp.bind((host, port))
            udp.setblocking(False)
        self.udp = udp
        self.port = self.udp.getsockname()[1]
        self.state_file = state_file
        self.recent = {}                # helper id -> {"addr", "name", "seen" (wall clock), "token", "played"}
        self.hid = self._load_state()
        self.dh_x = int.from_bytes(os.urandom(32), "big")
        self.dh_pub = pow(2, self.dh_x, DH_P).to_bytes(DH_LEN, "big")
        self.hs = {}                    # helper id -> Handshake
        self.vouched = []
        self.refused = {}               # (why, IP) -> held until (_log_once), least recently logged first
        self.refused_lines = [0.0, 0, 0]    # this window's end, refused-HELLO lines in it, and those not logged
        self.strikes = {}               # IP -> [strikes, first strike, ignored until]: addresses with no link
        self.dh_starts = collections.deque()    # (when, IP): first-contact key agreements in DH_WINDOW_S
        self.lan_starts = collections.deque()   # (when, IP): LAN-lobby candidates made in LAN_CAND_WINDOW_S
        self.dgram_error_log = 0.0      # when the next datagram error may be logged with its traceback
        self.room = room
        self.matchmaker = matchmaker        # an object, or a callable returning one (lazy import)
        self.stun_host = stun
        self.broadcast_ports = broadcast_ports
        self.peers = {}
        self.cands = []
        self.next_idx = 1
        self.local = {"name": "", "game": 0, "title": "", "where": W_AWAY, "partner": NO_HID, "pick": 0}
        self.ready_for = None           # the one peer (helper id) our Saturn chose to start with
        self.epoch = 0
        self.go_sent = None             # (key, nonce, next send) while both sides look ready
        self.patch = None               # Patch, pending or active
        self.done = collections.OrderedDict()
        self.deliver = lambda data: False
        self.hangup = lambda: None      # drop our Saturn's call: its game sees carrier loss and redials
        self.next_save = clock() + SAVE_S
        self.started = clock()
        self.relink_next = {}
        self.info_seq = 0
        self.flags = 0
        self.find = None
        self.gen = 0
        self.ext = None
        self.events = queue.Queue()
        self.wake_r, self.wake_w = socket.socketpair()
        self.wake_r.setblocking(False)
        self.stun_wait = {}
        self.notes = Notes(self)
        self.stats = dict(tx=0, rx=0, info_tx=0, info_rx=0, hello_tx=0, bye_tx=0, ignored=0, go_tx=0, data_tx=0,
                          data_rx=0, relinks=0, refused=0, bad_tag=0, replayed=0, intro_tx=0, intro_rx=0, mm=0,
                          struck=0, blocked=0, dh_capped=0, lan_capped=0, dgram_errors=0)
        # the lobby
        self.lobby_on = lobby
        self.online = True              # the player's ONLINE choice
        self.in_lobby = False
        self.present = False            # our Saturn is on the helper call: in the switchboard or a relayed game
        self.ever_present = False
        self.absent_since = clock()
        self.last_touch = clock()
        self.touch_counts = True        # False for a Saturn that cannot say it was touched (idle never applies)
        self.idle_left = self.gone_left = False
        self.loading = False            # we sent a load_core; the next HELLO ends it
        self.returning = False          # our Saturn left its game for the room: held as loading, shown returning
        self.sync = "host"              # --sync: "edge" starts a lockstep session edge-decided when every helper can
        self.returning_until = None
        self.reconnecting = False       # our Saturn went away unexpectedly while in a room (no BYE, LOADING or leave)
        self.saturn_bye = False         # our Saturn said BYE on this call: its going away is deliberate
        self.hold_said = False
        self.phase = None               # "look" or "listen" while in the lobby
        self.look_kind = None           # "join", "heal" (once, if the join look found nobody) or "refresh"
        self.look_tries = self.look_nobody = 0
        self.look_next = 0.0
        self.look_cand = None
        self.need_heal = False
        self.merge_at, self.merge_step, self.look_out = None, 0, False   # the heal ladder (MERGE_S)
        self.entry = False              # we believe the matchmaker holds a waiting entry for us
        self.next_status = self.next_rewait = self.heal_at = None
        self.mm_q = queue.Queue()
        self.mm_busy = 0
        self.mm_plan = []
        self.mm_sync = mm_sync
        self.mm_error = False
        self.mm_last = 0.0
        self.mm_thread = None
        self.mm_issued = -1e9
        self.mm_retry_at = None
        self.entry_ip = None
        self.stun_next = None
        self.intro_sent = {}            # (hid, hid) -> when we last introduced that pair
        self.lan_ports = LAN_PORTS
        self.lan_addr = "255.255.255.255"
        self.lan_n, self.lan_since, self.lan_next = NO_NONCE, 0.0, 0.0
        self.suffixes = {}              # hid -> the id bytes (hex) shown after its name, kept for the session
        self.lan_tries = {}             # public port -> introductions' LAN rounds sent to it, until one links
        self.intro_seen = {}            # (hid, hid) -> when we first saw that pair unlinked
        self.hung_up = {}               # hid -> until when we refuse it (INFO lists it so nobody introduces it)
        # asking to play, and the pending start
        self.ask = None
        self.want, self.want_t, self.want_done_t, self.want_until = 0, 0, 0, None
        self.want_pick = False          # want came from a pick (the partner loads it), not an old Saturn's READY
        self.want_launch = False        # this helper is loading the wanted disc
        self.on_want = lambda game: None    # the partner picked a game: the Helper loads it if it can
        self.on_game_over = lambda game, why: None      # a game our Saturn was playing ended
        self.hook_reset = lambda game: False            # a switch to game: our Saturn's hook resets it (no launcher)
        self.leave_to_room = lambda: False              # our Saturn leaves its game: True when we load the lobby disc
        self.retry_boot = lambda game: None             # our Saturn's game never ran: how its disc loads again, or None
        self.reset_needed = False                       # a switch left our Saturn in the old game: its player resets
        self.drop_line = lambda why: None               # end the local call (the Server's)
        self.drain_saturn = lambda: None                # read what our Saturn sent that is still unread (the Server's)
        self.games_source = lambda: (0, [], True)   # (gen, [(id, title)], plain)
        self.ls = None                  # Lockstep, when a session file is given (or a room starts one)
        self.lag_probe = None           # --lag-probe's scenario (LagProbe.parse), for every session
        self.lt = None                  # the Helper's LinkTest
        self.my_save = None             # our Saturn's save for its disc (b"": it has none), from SAVE_PUT
        self.my_save_game = 0
        self.save_due = False           # our Saturn said it sends one (HELLO cap) and has not yet
        self.save_t = 0.0               # when our Saturn's last save frame (SAVE_PUT, SAVE?) came: a START waits from it
        self.start_cancelled = lambda game, why: None   # a room's start ended before our Saturn's GO
        self.rooms_client = False       # our Saturn's program shows rooms
        self.pings_client = False       # our Saturn says CAP_PINGS (or is Aether's menu): STATE / ROOM carry pings
        self.roster_client = False      # our Saturn says CAP_ROSTER: STATE's roster gen, pings in PING_STEPS
        self.roster_gens = Generations()
        self.rooms = Rooms(self)
        self.disc = None                # (game, (files, whole) our Saturn sent, (files, whole) of its file here)
        self.discs = DiscCheck(self)

    # -- identity and recent peers, kept across restarts --

    def _load_state(self):
        try:
            with open(self.state_file) as f:
                d = json.load(f)
            hid = bytes.fromhex(d["id"])
            if len(hid) != 8:
                raise ValueError("id")
            for k, v in d.get("peers", {}).items():
                token = bytes.fromhex(v.get("token", ""))
                if len(token) != TOKEN_LEN:
                    continue            # a version 3 entry: no token, so it can never link again
                self.recent[bytes.fromhex(k)] = {"addr": (str(v["addr"][0]), int(v["addr"][1])),
                                                 "name": str(v.get("name", "")), "seen": float(v["seen"]),
                                                 "token": token, "played": bool(v.get("played"))}
            log.info("identity %s from %s; %d recent peers", hid.hex(), self.state_file, len(self.recent))
            return hid
        except (OSError, TypeError, ValueError, KeyError, IndexError) as e:
            hid = os.urandom(8)
            if self.state_file:
                log.info("new identity %s (%s: %s)", hid.hex(), self.state_file, e)
            self.hid = hid
            self._save_state()
            return hid

    def _save_state(self):
        now = self.wall()
        for p in self.peers.values() if hasattr(self, "peers") else ():
            if p.state == "linked":
                self.recent[p.hid] = {"addr": p.addr, "name": p.name, "seen": now, "token": p.token,
                                      "played": p.played}
        keep = sorted(self.recent.items(), key=lambda kv: -kv[1]["seen"])[:RECENT_MAX]
        self.recent = dict(keep)
        if not self.state_file:
            return
        d = {"id": self.hid.hex(), "peers": {k.hex(): {"addr": list(v["addr"]), "name": v["name"], "seen": v["seen"],
                                                       "token": v["token"].hex(), "played": v["played"]}
                                             for k, v in self.recent.items()}}
        tmp = self.state_file + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(d, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.state_file)
        except OSError as e:
            log.warning("cannot write %s: %s", self.state_file, e)

    def _is_recent(self, hid):
        r = self.recent.get(hid)
        return r is not None and self.wall() - r["seen"] < RECENT_S

    def _forget_recent(self, hid):
        self.hs.pop(hid, None)
        if self.recent.pop(hid, None) is not None:
            self._save_state()

    def _tokens(self, hid):
        """Tokens a HELLO from hid may prove: a live link's or a recent peer's, and a handshake's in progress."""
        out = []
        p = self.peers.get(hid)
        if p is not None and p.state != "gone":
            out.append(p.token)
        elif self._is_recent(hid):
            out.append(self.recent[hid]["token"])
        h = self.hs.get(hid)
        if h is not None and h.pending() and h.key not in out:
            out.append(h.key)
        return out

    def _refuse(self, why, addr):
        self.stats["refused"] += 1
        now = self.clock()
        key = (why, addr[0])
        if now <= self.refused.get(key, -1e9):
            return                      # this reason from this IP was logged in the last REFUSED_LOG_S
        w = self._refused_window(now)
        if w[1] >= REFUSED_LINES_MAX:
            w[2] += 1
            return
        w[1] += 1
        self._log_once(key, now, REFUSED_LOG_S)
        log.info("HELLO from %s:%d ignored: %s", addr[0], addr[1], why)

    def _refused_window(self, now):
        """[ends, lines, not logged] for refused-HELLO lines this REFUSED_LOG_S; a new window logs the last count."""
        w = self.refused_lines
        if now >= w[0]:
            if w[2]:
                log.info("%d more refused HELLOs not logged (at most %d lines per %.0f s)", w[2], REFUSED_LINES_MAX,
                         REFUSED_LOG_S)
            w[0], w[1], w[2] = now + REFUSED_LOG_S, 0, 0
        return w

    def _log_once(self, key, now, hold):
        """True when key's log line may be written now, and then it is held for hold s (self.refused)."""
        t = self.refused
        if now <= t.get(key, -1e9):
            return False
        if key not in t and len(t) >= REFUSED_LOG_MAX:
            for k in [k for k, until in t.items() if now > until]:
                del t[k]
            if len(t) > REFUSED_LOG_MAX - REFUSED_LOG_MAX // 4:     # a quarter free, so a flood scans this rarely
                for k in list(itertools.islice(t, len(t) - (REFUSED_LOG_MAX - REFUSED_LOG_MAX // 4))):
                    del t[k]
        t.pop(key, None)
        t[key] = now + hold
        return True

    # -- sending --

    def _sendto(self, data, addr):
        try:
            self.udp.sendto(data, addr)
            self.stats["tx"] += 1
        except OSError as e:
            log.debug("send to %s:%d: %s", addr[0], addr[1], e)

    def _send(self, dtype, body, p):
        """An authenticated datagram on p's link: counter, body, tag."""
        if p.sess is None:
            return
        p.tx_ctr += 1
        data = DGRAM + bytes([dtype]) + self.hid + struct.pack(">I", p.tx_ctr) + body
        self._sendto(data + _mac(p.sess, data)[:TAG_LEN], p.addr)

    def _hello(self, addr, n, echo=NO_NONCE, key=None, first=False, reply=False, target=0, lan=False):
        ext = self.ext[1] if self.ext else 0
        flags = (HELLO_REPLY if reply else 0) | (HELLO_FIRST if first else 0) | (HELLO_LAN if lan else 0)
        head = struct.pack(">BBHH", VERSION, flags, target, ext) + n + echo + (self.dh_pub if first else b"")
        mac = _mac(key, b"hello", self.hid, head)[:HELLO_MAC] if key else bytes(HELLO_MAC)
        self._sendto(DGRAM + bytes([D_HELLO]) + self.hid + head + mac, addr)
        self.stats["hello_tx"] += 1

    def _info(self, p):
        self.info_seq += 1
        L = self.local
        if p.ver >= LOBBY_HELPER_VERSION:
            ready = [self.ready_for] if self.ready_for else []
        else:
            ready = [self.ask] if self.ask else []      # an older helper reads it as READY in its game
        body = (struct.pack(">IBII", self.info_seq, self._where_out(), L["game"], self.epoch) +
                _pack_str(L["name"], 12) + _pack_str(L["title"], TITLE_MAX) + bytes([len(ready)]) + b"".join(ready) +
                L["partner"] + struct.pack(">I", L["pick"]))
        gen, _, plain = self.games_source()
        now = self.clock()
        members = [q.hid for q in self.peers.values() if q.state == "linked" and q.sess][:MAX_PEERS]
        members += [h for h, t in self.hung_up.items() if now < t and h not in members][:MAX_PEERS]
        ext = socket.inet_aton(self.ext[0]) if self.ext else bytes(4)
        body += (bytes([self._lflags(plain)]) + struct.pack(">H", self._absent_out()) + ext + (self.ask or NO_HID) +
                 struct.pack(">IIB", self.want, self.want_t if self.want_pick else 0, gen & 0xFF) +
                 bytes([len(members)]) + b"".join(members))
        # then our stamp, the echo of its last one and how long we held it (ms): its round trip to us. An
        # older helper stops reading at the members.
        hold = min(0xFFFF, int((now - p.echo_at) * 1000)) if p.echo else 0
        xf = (X_RETURNING if self.returning else 0) | (X_RECONNECTING if self.away_said() else 0) | \
            (X_EDGE if self.sync == "edge" else 0)
        body += struct.pack(">IIH", self._ms(now), p.echo, hold) + bytes([xf])
        body += struct.pack(">H", self.ext[1] if self.ext else 0)     # HELLO's may predate our STUN answer
        self._send(D_INFO, body, p)
        self.stats["info_tx"] += 1
        p.next_info = self.clock() + INFO_S
        if self.disc and (p.disc_sent is None or p.disc_sent[0] != self.disc or now - p.disc_sent[1] >= DISC_RESEND_S):
            self._send_disc(p, now)

    def _send_disc(self, p, now):
        g, sat, f = self.disc
        self._send(D_DISC, struct.pack(">IIIII", g, sat[0], sat[1], f[0], f[1]), p)
        p.disc_sent = (self.disc, now)

    def set_disc(self, game, sat, here):
        """Our Saturn said HELLO from game: sat, the (files, whole) ids it sent, here, those of the disc file on this
        host (0: unknown)."""
        d = (game, tuple(sat), tuple(here))
        if d == self.disc:
            return
        self.disc = d
        now = self.clock()
        for p in self.peers.values():
            if p.state == "linked" and p.sess:
                self._send_disc(p, now)
        self.discs.check()

    def _on_disc(self, p, body):
        if len(body) < 20:
            return
        g, s0, s1, f0, f1 = struct.unpack(">IIIII", body[:20])
        d = (g, (s0, s1), (f0, f1))
        if d != p.disc:
            p.disc = d
            self.discs.check()

    @staticmethod
    def _ms(now):
        return (int(now * 1000) & 0xFFFFFFFF) or 1

    def ping_ms(self, p):
        """the round trip to a linked peer's helper in ms, 0xFFFF when unknown."""
        if p is None or p.state != "linked" or p.rtt is None:
            return 0xFFFF
        return min(0xFFFE, int(round(p.rtt * 1000)))

    def ping_stepped(self, p):
        """ping_ms as the top of its PING_STEPS step, which moves only once ping_ms leaves it by PING_HOLD."""
        ms = self.ping_ms(p)
        if ms == 0xFFFF:
            p.ping_step = None
            return ms
        i = p.ping_step
        if i is None or not ping_in_step(ms, i):
            i = p.ping_step = next(k for k, top in enumerate(PING_STEPS) if ms <= top)
        return PING_STEPS[i]

    def _where_out(self):
        where = self.local["where"]
        if self.lobby_on and where == W_SWITCHBOARD and not self.present:
            return W_AWAY
        return where

    def _lflags(self, plain):
        now = self.clock()
        f = (L_LOBBY if self.in_lobby else 0) | (L_PRESENT if self.present else 0)
        f |= L_LOADING if self.loading or self.returning else 0
        f |= L_PLAIN if plain else 0
        f |= L_FULL if self.full() else 0
        f |= L_ROOMS if self.rooms_client else 0
        f |= L_LEFT if self.out_of_lobby() else 0
        if self.present and self.touch_counts and now - self.last_touch >= IDLE_S:
            f |= L_IDLE
        return f

    def _absent_out(self):
        if not self.ever_present:
            return ABSENT_NEVER
        if self.present or self.absent_since is None:
            return 0
        return min(ABSENT_NEVER - 1, int(self.clock() - self.absent_since))

    def _bye(self, p, reason=BYE_HANGUP):
        for _ in range(3):
            self._send(D_BYE, bytes([reason]), p)
        self.stats["bye_tx"] += 3

    def _info_all(self):
        for p in self.peers.values():
            if p.state in ("linked", "lost"):
                self._info(p)

    def set_local(self, **kw):
        changed = {k: v for k, v in kw.items() if self.local.get(k) != v}
        if not changed:
            return
        self.local.update(changed)
        self._update_ready(quiet=True)
        self._info_all()
        self._try_match()

    # -- the Saturn's requests --

    def active(self):
        return [p for p in self.peers.values() if p.state != "gone"]

    def listed(self):
        return sorted(self.peers.values(), key=lambda p: p.idx)

    def shown_name(self, p):
        """p's name, with its helper id's first bytes once ours or another player's is the same (then all session)."""
        sfx = self.suffixes.get(p.hid)
        u = p.name.upper()
        if sfx is None and u and (u == self.local["name"].upper() or
                                  any(q is not p and q.state != "gone" and q.name.upper() == u
                                      for q in self.peers.values())):
            sfx = self.suffixes[p.hid] = self._suffix(p)
        return _suffixed(p.name, sfx) if sfx and p.name else p.name

    def _suffix(self, p):
        """As few id bytes as keep p's shown name apart from every other name shown, or due to be."""
        taken = {self.local["name"].upper()}
        for q in self.peers.values():
            if q is not p:
                taken.add(q.name.upper())
                q_sfx = self.suffixes.get(q.hid) or ("%02X" % q.hid[0] if q.name.upper() == p.name.upper() else None)
                if q_sfx:
                    taken.add(_suffixed(q.name, q_sfx).upper())
        for n in range(1, 4):
            if _suffixed(p.name, p.hid[:n].hex().upper()).upper() not in taken:
                break
        return p.hid[:n].hex().upper()

    def adopt_name(self, p, shown):
        """The name an introducer showed for p: take its suffix as ours."""
        base, _, sfx = shown.rpartition("-")
        name = base if p.name in ("", shown) else p.name
        if (p.hid not in self.suffixes and base and 2 <= len(sfx) <= 6 and len(sfx) % 2 == 0 and
                sfx == p.hid[:len(sfx) // 2].hex().upper() and _suffixed(name, sfx) == shown):
            self.suffixes[p.hid], p.name = sfx, name

    def shown(self):
        """The peers a player sees: not one that left the lobby and kept only the household link."""
        return [p for p in self.listed() if not p.lflags & L_LEFT]

    def out_of_lobby(self):
        return self.lobby_on and not self.in_lobby

    def _row_where(self, p, switching, lobby):
        where = {"lost": W_LOST, "gone": W_GONE}.get(p.state, p.where)
        game = p.game
        if where == W_PLAYING and p.partner != self.hid:
            where = W_WITH_OTHER
        if lobby and p.state == "linked" and p.xflags & X_RETURNING:
            return W_RETURNING, 0
        if lobby and p.state == "linked" and p.xflags & X_RECONNECTING and where in (W_CONNECTING, W_SWITCHBOARD, W_AWAY):
            return W_RECONNECTING, 0
        if lobby and p.state == "linked" and p.lflags & L_LOADING and where in (W_CONNECTING, W_SWITCHBOARD, W_AWAY):
            return W_LOADING, p.pick or p.want or game
        if switching and p.pick and where in (W_CONNECTING, W_SWITCHBOARD, W_AWAY):
            return W_SWITCHING, p.pick
        if lobby and where == W_SWITCHBOARD and p.lflags & L_IDLE:
            return W_IDLE, game
        return where, game

    def state_body(self, switching=False, flags=0, ver=0, start=0, games_gen=0, held=None):
        """STATE; switching: the Saturn knows W_SWITCHING. A lobby Saturn (ver 5) gets one page from start, flag
        bytes for asking, and a trailer. A roster client's held: the roster gen its POLL says it holds."""
        lobby = ver >= LOBBY_SATURN_VERSION
        roster = lobby and self.roster_client
        everyone = self.shown()
        partner = self.partner_peer()
        now = self.clock()
        if roster:
            rows = [self._state_row(p, switching, lobby, partner, now) for p in everyone]
            pings = [self.ping_stepped(p) for p in everyone] if self.pings_client else []
            gen = self.roster_gens("roster", (tuple(rows), tuple(pings)))
            if start == 0 and held == gen:
                start = len(everyone)        # no rows: the client's stand
            shown = everyone[start:start + STATE_PAGE]
            rows = b"".join(rows[start:start + STATE_PAGE])
        else:
            shown = everyone[start:start + STATE_PAGE] if lobby else everyone[:OLD_STATE_ROWS]
            rows = b"".join(self._state_row(p, switching, lobby, partner, now) for p in shown)
        fl = self.flags | flags | (F_FINDING if self.phase == "look" else 0)
        if self.lobby_on and self.mm_error:
            fl |= F_FIND_ERROR
        body = bytes([fl, len(shown)]) + rows
        if lobby:
            body += bytes([min(len(everyone), 255), 0 if roster and not shown else start, self.lobby_state(),
                           partner.idx if partner else 0])
            body += struct.pack(">IBB", self.want, int(self.want_launch), games_gen & 0xFF)
            body += bytes(self.rooms.gens())    # rooms gen, our room's gen (a client re-reads ROOMS?/ROOM?)
            secs = self.rooms.countdown()
            body += bytes([0xFF if secs is None else min(secs, 0xFE)])
        if roster:
            # then the roster gen, and with pings a u16 for each row (no count): five rows fill the 126 bytes
            return body + bytes([gen]) + b"".join(struct.pack(">H", v) for v in pings[start:start + len(shown)])
        if lobby and self.pings_client:
            # then this page's rows' pings (ms, 0xFFFF unknown): five fill the 126-byte body exactly
            body += bytes([len(shown)]) + b"".join(struct.pack(">H", self.ping_ms(p)) for p in shown)
        return body

    def _state_row(self, p, switching, lobby, partner, now):
        where, game = self._row_where(p, switching, lobby)
        where = W_RETURNING if where == W_RECONNECTING else where
        if lobby:
            mine = ((R_ASKED if self.ask == p.hid else 0) | (R_PARTNER if partner is p else 0) |
                    (R_READY if self.ready_for == p.hid else 0))
            theirs = ((R_THEY_ASKED if p.ask == self.hid and not p.hide_ask else 0) |
                      (R_DECLINED if now < p.declined_until else 0) | (R_THEY_READY if self._they_ready(p) else 0))
        else:
            mine = int(self.ready_for == p.hid or self.ask == p.hid)
            theirs = int(self._they_ready(p) or (p.state == "linked" and p.ask == self.hid))
        nm = self.shown_name(p).encode("ascii", "replace")[:12]
        return struct.pack(">BBIBB", p.idx, where, game, mine, theirs) + nm + bytes(12 - len(nm))

    def lobby_state(self):
        if not self.lobby_on:
            return LB_OFF
        if not self.online:
            return LB_OFFLINE
        if self.idle_left:
            return LB_IDLE_LEFT
        if self.gone_left:
            return LB_GONE_LEFT
        if not self.in_lobby:
            return LB_OFF
        if self.full():
            return LB_FULL
        return LB_LOOKING if self.phase == "look" else LB_IN

    def title_for(self, game):
        if game == self.local["game"]:
            return self.local["title"]
        for p in self.peers.values():
            if p.game == game and p.title:
                return p.title
            if p.games and game in p.games:
                return p.games[game]
        return ""

    def drop(self, idx):
        hit = [p for p in self.peers.values() if idx == 0xFF or p.idx == idx]
        for p in hit:
            if p.state != "gone":
                self._bye(p)
            self._peer_ended(p, "we hung up")
            del self.peers[p.hid]
            self._forget_recent(p.hid)
            self.hung_up[p.hid] = self.clock() + RECENT_S
            log.info("hung up on %s", p.label())
        return bool(hit)

    def full(self):
        return len(self.active()) >= MAX_PEERS

    # -- asking to play (design 5): one partner at a time; then either picks a game and both start it --

    def partner_peer(self):
        """The other seat of the relay game our room is starting, else the peer we asked that asked us back."""
        if self.rooms.mate is not None and self.want:
            p = self.peers.get(self.rooms.mate)
            return p if p is not None and p.state == "linked" else None
        p = self.peers.get(self.ask) if self.ask else None
        return p if p is not None and p.state == "linked" and p.ask == self.hid else None

    def ask_peer(self, idx):
        """Ask p to play, or accept p's ask. 0 or the E_ code."""
        p = self._peer_by_idx(idx)
        if p is None or p.state != "linked" or p.lflags & L_LEFT:
            return E_NO_PEER
        if self.patch:
            return E_BUSY
        if self.ask != p.hid:
            self._set_ask(p.hid, "asked %s to play" % p.label() if p.ask != self.hid else
                          "accepted %s's ask" % p.label())
        p.hide_ask = False
        return 0

    def _set_ask(self, hid, why):
        self.ask = hid
        self.want, self.want_until, self.want_launch = 0, None, False
        if why:
            log.info(why)
        self._update_ready()
        self._info_all()

    def decline(self, idx):
        p = self._peer_by_idx(idx)
        if p is None:
            return E_NO_PEER
        if p.state == "linked":
            for _ in range(3):
                self._send(D_DECLINE, b"", p)
        p.hide_ask = True
        log.info("declined %s's ask", p.label())
        if self.ask == p.hid:
            self._set_ask(None, None)
        return 0

    def _on_decline(self, p):
        if self.ask != p.hid:
            return
        p.declined_until = self.clock() + DECLINED_S
        self._set_ask(None, "%s declined" % p.label())

    def pick_want(self, game):
        """Our player picked game to play with the partner: both systems load it, then start it."""
        p = self.partner_peer()
        if p is None:
            return E_NOT_PARTNER
        if self.patch:
            return E_BUSY
        self.want_t = max(self.want_t, p.want_t, self.want_done_t) + 1
        self.want, self.want_until, self.want_launch, self.want_pick = game, self.clock() + WANT_S, False, True
        log.info("picked %08X to play with %s (pick %d)", game, p.label(), self.want_t)
        self._update_ready()
        self._info_all()
        return 0

    def drop_want(self, why):
        """The pending start ends here (our client cannot load it); the same pick is never adopted again."""
        if not self.want:
            return
        p = self.partner_peer()
        self.want_done_t = max(self.want_t, p.want_t if p else 0, self.want_done_t)
        log.info("pick %08X dropped: %s", self.want, why)
        self.want, self.want_until, self.want_launch = 0, None, False
        self._update_ready()
        self._info_all()

    def _adopt_want(self, p):
        if (p is not self.partner_peer() or not p.want or p.want == self.want or p.want_t <= self.want_done_t or
                (p.want_t, p.hid) <= (self.want_t, self.hid)):
            return
        self.want, self.want_t, self.want_pick = p.want, p.want_t, True
        self.want_until, self.want_launch = self.clock() + WANT_S, False
        log.info("%s picked %08X to play with us", p.label(), p.want)
        self.on_want(p.want)

    def _ready_target(self):
        """The peer the latch may start our current game with now, or None."""
        p = self.partner_peer()
        g, L = self.local["game"], self.local
        if p is None or self.patch or not g or L["where"] != W_SWITCHBOARD or (self.lobby_on and not self.present):
            return None
        if p.members is None:           # an older helper: its READY is for its own game
            return p.hid if p.game == g and self.want in (0, g) else None
        return p.hid if self.want == g else None

    def _update_ready(self, quiet=False):
        if self.patch:
            return                      # a start is agreed: ready stays as the peer saw it until our GO
        t = self._ready_target()
        if t == self.ready_for:
            return
        self.ready_for = t
        self.epoch += 1
        self.go_sent = None
        if t is not None:
            log.info("ready to start %08X with %s (epoch %d)", self.local["game"], self.peers[t].label(), self.epoch)
        if not quiet:
            self._info_all()
        self._try_match()

    def start_find(self, room, role, addr=None):
        """False when every peer slot is taken."""
        self.cancel_find(quiet=True)
        if self.full():
            log.info("FIND refused: %d peers already", MAX_PEERS)
            return False
        room = room or self.room
        if self.lobby_on and role != ROLE_DIRECT:
            self.relook("FIND from the Saturn")
            return True
        self.flags = (self.flags & ~F_RESULTS) | F_FINDING
        self.gen += 1
        self.find = Find(room, role, self.gen)
        if role == ROLE_DIRECT:
            log.info("FIND direct %s:%d", addr[0], addr[1])
            self._add_candidate(addr)
            return True
        log.info("FIND room %s role %s", room, ("wait", "join", "auto")[role])
        f = self.find
        f.thread = threading.Thread(target=self._find_run, args=(f,), daemon=True)
        f.thread.start()
        return True

    def cancel_find(self, quiet=False):
        if self.find:
            self.find.stop.set()
            if not quiet:
                log.info("FIND cancelled")
        self.find = None
        self.cands = []
        self.flags &= ~F_FINDING

    def shutdown(self):
        if self.find:
            self.find.stop.set()
        self.end_patch("helper stopping")
        self.rooms.leave_all("helper stopping")
        self._save_state()
        for p in self.peers.values():
            if p.state != "gone":
                self._bye(p, BYE_STOPPING)
        if self.entry and self.entry_ip:
            t = threading.Thread(target=self._deregister, args=(self.room, self.entry_ip), daemon=True)
            t.start()
            t.join(3.0)
            self.entry = False
        self.mm_q.put((None, ()))
        log.info("links closed: %s", " ".join("%s %d" % kv for kv in sorted(self.stats.items())))

    # -- the find worker (blocking HTTP lives here, never in the loop) --

    def _post(self, *ev):
        self.events.put(ev)
        try:
            self.wake_w.send(b"x")
        except OSError:
            pass

    def _mm(self):
        if callable(self.matchmaker) and not hasattr(self.matchmaker, "match"):
            self.matchmaker = self.matchmaker()
        return self.matchmaker

    def _stun(self, f):
        try:
            host = socket.gethostbyname(self.stun_host[0])
        except OSError as e:
            log.warning("STUN %s: %s", self.stun_host[0], e)
            return None
        for _ in range(3):
            holder, ev = {}, threading.Event()
            self._post("stun", (host, self.stun_host[1]), holder, ev)
            if ev.wait(1.5) and holder.get("addr"):
                return holder["addr"]
            if f.stop.is_set():
                return None
        log.warning("STUN %s:%d: no answer", host, self.stun_host[1])
        return None

    def _find_run(self, f):
        result, registered, ext, mm = F_FIND_NONE, False, None, None
        try:
            mm = self._mm()
            ext = self._stun(f)
            if not ext:
                result = F_FIND_ERROR
                return
            log.info("STUN: link port %d is %s:%d outside", self.port, ext[0], ext[1])
            self._post("ext", ext)
            deadline = time.monotonic() + FIND_S
            mode = "wait" if f.role == ROLE_WAIT else "join"
            last_stun = time.monotonic()
            until = deadline
            while not f.stop.is_set() and time.monotonic() < deadline:
                if mode == "join":
                    opp = mm.match(f.room, ext[0], ext[1])
                    log.info("matchmaker match room %s -> %s", f.room, "%s:%d" % opp if opp else "nobody waiting")
                    if opp:
                        self._post("candidate", f, opp, ext)
                        result = None
                        return
                    if f.role == ROLE_JOIN:
                        return
                    mode = "wait"
                    until = min(deadline, time.monotonic() + random.uniform(10, 20))
                    continue
                if not registered:
                    registered = mm.wait(f.room, ext[0], ext[1])
                    log.info("matchmaker wait room %s as %s:%d -> %s", f.room, ext[0], ext[1],
                             "registered" if registered else "failed")
                    if not registered:
                        f.stop.wait(1.0)
                        continue
                opp = mm.status(f.room, ext[0])
                if opp:
                    registered = False
                    log.info("matchmaker status room %s -> matched %s:%d", f.room, opp[0], opp[1])
                    self._post("candidate", f, opp, ext)
                    result = None
                    return
                if time.monotonic() - last_stun > STUN_S:
                    last_stun = time.monotonic()
                    now_ext = self._stun(f)
                    if now_ext and now_ext != ext:
                        log.info("STUN: mapping moved to %s:%d; registering again", now_ext[0], now_ext[1])
                        mm.timeout(f.room, ext[0])
                        registered, ext = False, now_ext
                        self._post("ext", ext)
                if f.role == ROLE_AUTO and time.monotonic() > until:
                    mm.timeout(f.room, ext[0])
                    log.info("matchmaker timeout room %s (trying a match again)", f.room)
                    registered, mode = False, "join"
                    continue
                f.stop.wait(1.0)
        except Exception as e:
            log.warning("FIND failed: %s: %s", type(e).__name__, e)
            result = F_FIND_ERROR
        finally:
            if registered and mm is not None and ext:
                try:
                    mm.status(f.room, ext[0])     # consume a match the peer's HELLO beat us to
                    mm.timeout(f.room, ext[0])
                    log.info("matchmaker timeout room %s (deregistered)", f.room)
                except Exception as e:
                    log.info("matchmaker timeout room %s failed: %s", f.room, e)
            if result is not None:
                self._post("find_end", f, result)

    # -- the loop side --

    def _add_candidate(self, addr, lan_target=0):
        now = self.clock()
        for p in self.active():
            if p.addr == addr:
                self._resolve(p)
                return
        self.cands.append(Candidate(addr, now, lan_target))

    def _resolve(self, p):
        """The current find reached p: new since it started, or a peer we already had."""
        if not self.find:
            return
        known = p.gen < self.find.gen
        log.info("FIND reached %s%s", p.label(), " (already linked: no new link)" if known else "")
        self.find.stop.set()
        self.find = None
        self.cands = []
        self.flags = (self.flags & ~(F_FINDING | F_RESULTS)) | (F_FIND_KNOWN if known else F_FIND_FOUND)

    def _events(self):
        try:
            while self.wake_r.recv(256):
                pass
        except OSError:
            pass
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                return
            kind = ev[0]
            if kind == "stun":
                _, addr, holder, done = ev
                txid = os.urandom(12)
                self.stun_wait[txid] = (holder, done)
                try:
                    self.udp.sendto(stun_request(txid), addr)
                except OSError as e:
                    log.debug("STUN send: %s", e)
            elif kind == "ext":
                self.ext = ev[1]
            elif kind == "candidate":
                _, f, opp, ext = ev
                if f is not self.find:
                    continue
                lan = opp[1] if opp[0] == ext[0] else 0     # same public address: no hairpin assumed
                self._add_candidate(tuple(opp), lan)
            elif kind == "mm":
                self._on_mm(*ev[1:])
            elif kind == "find_end":
                _, f, result = ev
                if f is self.find:
                    self.find = None
                    self.cands = []
                    self.flags = (self.flags & ~(F_FINDING | F_RESULTS)) | result
                    log.info("FIND ended: %s", "error" if result == F_FIND_ERROR else "nobody found")

    def on_readable(self, sock):
        if sock is self.wake_r:
            self._events()
            return
        addr = None
        while True:
            try:
                data, addr = self.udp.recvfrom(2048)
                self._datagram(data, addr)
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                log.debug("recv: %s", e)
                return
            except Exception:                   # one datagram's bug must not stop the helper
                self.stats["dgram_errors"] += 1
                now = self.clock()
                if now >= self.dgram_error_log:     # the log is on our disk: a traceback now and then
                    self.dgram_error_log = now + DGRAM_ERROR_LOG_S
                    log.exception("datagram from %s ignored after an error (%d so far)", addr,
                                  self.stats["dgram_errors"])
                if addr is not None:
                    self._strike(addr, now, "a datagram that raised")

    def _datagram(self, data, addr):
        now = self.clock()
        if data[:4] != DGRAM:
            got = stun_parse(data)
            if got and got[0] in self.stun_wait:
                holder, done = self.stun_wait.pop(got[0])
                holder["addr"] = got[1]
                done.set()
            else:
                self.stats["ignored"] += 1
            return
        if len(data) < 13:
            if not self._ignoring(addr, now):
                self.stats["ignored"] += 1
                self._strike(addr, now, "a datagram too short")
            return
        dtype, hid = data[4], bytes(data[5:13])
        if hid == self.hid:
            return
        if dtype == D_HELLO:
            self._on_hello(hid, addr, bytes(data[13:]), now)
            return
        p = self.peers.get(hid)
        if p is None or p.state == "gone" or p.sess is None or len(data) < 17 + TAG_LEN:
            self.stats["ignored"] += 1
            return
        if not hmac.compare_digest(_mac(p.sess, data[:-TAG_LEN])[:TAG_LEN], data[-TAG_LEN:]):
            if not self._ignoring(addr, now):
                self.stats["bad_tag"] += 1
                self._strike(addr, now, "a datagram whose tag does not match")
            return
        if not self._fresh(p, struct.unpack(">I", data[13:17])[0]):
            self.stats["replayed"] += 1
            return
        body = bytes(data[17:-TAG_LEN])
        self.stats["rx"] += 1
        p.last_rx = now
        if p.addr != addr:
            log.info("%s moved to %s:%d", p.label(), addr[0], addr[1])
            p.addr = addr
        if p.state == "lost" and dtype != D_BYE:
            log.info("%s is back after %.1fs", p.label(), now - p.since)
            p.state, p.since = "linked", now
            self._back(p)
        if dtype == D_INFO:
            self._on_info(p, body)
        elif dtype == D_GO:
            self._on_go(p, body)
        elif dtype == D_DATA:
            self._on_data(p, body)
        elif dtype == D_HANGUP:
            self._on_hangup(p, body)
        elif dtype == D_INTRO:
            self._on_intro(p, body, now)
        elif dtype == D_DECLINE:
            self._on_decline(p)
        elif dtype == D_GAMES_Q:
            self._on_games_q(p, body)
        elif dtype == D_GAMES:
            self._on_games(p, body)
        elif (D_LS_START <= dtype <= D_LS_END or
              dtype in (D_LS_HEALTH, D_LS_MAP, D_LS_SEAT, D_LS_SAVE, D_LS_STOP, D_LS_EDGE)) and self.ls:
            self.ls.on_datagram(dtype, p, body)
        elif dtype == D_LT and self.lt:
            self.lt.on_datagram(p, body)
        elif dtype == D_ROOM:
            self.rooms._on_room(p, body)
        elif dtype == D_ROOM_REQ:
            self.rooms._on_req(p, body)
        elif dtype == D_ROOM_NO:
            self.rooms._on_no(p, body)
        elif dtype == D_NOTE:
            self.notes.on_datagram(p, body)
        elif dtype == D_DISC:
            self._on_disc(p, body)
        if p.intro_due and dtype == D_INFO:
            p.intro_due = False         # its first INFO: it holds the session too, and we know its name
            self._introduce(p)
        elif dtype == D_BYE:
            if body[:1] == bytes([BYE_STOPPING]):
                if p.state == "linked":
                    p.state, p.since = "lost", now
                    p.last_rx = now - LOSS_S
                    log.info("%s: its helper is stopping (BYE); kept to relink", p.label())
                    self._peer_ended(p, "its helper stopped")
                return
            p.state, p.since = "gone", now
            log.info("%s hung up (BYE)", p.label())
            self._peer_ended(p, "it hung up")
            self._forget_recent(p.hid)

    @staticmethod
    def _fresh(p, ctr):
        """False for a counter this session has already seen (a replay) or one too old to tell."""
        if ctr > p.rx_max:
            shift = ctr - p.rx_max
            p.rx_mask = ((p.rx_mask << shift) | 1) & ((1 << REPLAY_WINDOW) - 1) if shift < REPLAY_WINDOW else 1
            p.rx_max = ctr
            return True
        d = p.rx_max - ctr
        if d >= REPLAY_WINDOW or (p.rx_mask >> d) & 1:
            return False
        p.rx_mask |= 1 << d
        return True

    # -- strikes and the first-contact cap: packets from addresses with no link only --

    def _known(self, addr):
        """An address we hold a link to, recently held one, or are reaching (a find, an introduction): never struck."""
        return (any(p.addr == addr and p.state != "gone" for p in self.peers.values()) or
                any(c.addr == addr for c in self.cands) or any(v.addr == addr for v in self.vouched) or
                any(r.get("addr") == addr for r in self.recent.values()))

    def _blocked(self, addr, now):
        e = self.strikes.get(addr[0])
        return e is not None and now < e[2]

    def _ignoring(self, addr, now):
        """True (and counted) when addr's IP struck out and addr is not one we know (its IP stays blocked)."""
        if not self.strikes or not self._blocked(addr, now) or self._known(addr):
            return False
        self.stats["blocked"] += 1
        return True

    def _strike(self, addr, now, why):
        if self._known(addr):
            return
        ip = addr[0]
        e = self.strikes.get(ip)
        if e is None or (now - e[1] > STRIKE_WINDOW_S and now >= e[2]):
            if e is None and len(self.strikes) >= STRIKE_ADDRS_MAX:
                self._trim_strikes(now)
            self.strikes.pop(ip, None)
            e = self.strikes[ip] = [0, now, 0.0]
        e[0] += 1
        self.stats["struck"] += 1
        if e[0] >= STRIKES_MAX and now >= e[2]:
            e[0], e[1], e[2] = 0, now, now + STRIKE_BLOCK_S
            log.info("%s ignored for %.0f s: %d bad packets (last from port %d: %s)", ip, STRIKE_BLOCK_S,
                     STRIKES_MAX, addr[1], why)

    def _trim_strikes(self, now):
        """The strike table full: one pass down to three quarters (a flood of new IPs scans it once per quarter),
        dropping the expired first, then the oldest, and blocked IPs only when nothing else is left."""
        old, live, blocked = [], [], []
        for ip, x in self.strikes.items():
            (blocked if now < x[2] else old if now - x[1] > STRIKE_WINDOW_S else live).append(ip)
        for ip in itertools.islice(itertools.chain(old, live, blocked),
                                   len(self.strikes) - (STRIKE_ADDRS_MAX - STRIKE_ADDRS_MAX // 4)):
            del self.strikes[ip]

    @staticmethod
    def _rate_ok(q, key, now, window, per_key, total):
        """Room in q (a deque of (when, key)) for one more from key in window: per_key each, total in all."""
        while q and now - q[0][0] >= window:
            q.popleft()
        if len(q) >= total or sum(1 for _, k in q if k == key) >= per_key:
            return False
        q.append((now, key))
        return True

    def _dh_ok(self, addr, now):
        """Room for one more first-contact key agreement from addr's IP (DH_IP_MAX each, DH_GLOBAL_MAX in all)."""
        return self._rate_ok(self.dh_starts, addr[0], now, DH_WINDOW_S, DH_IP_MAX, DH_GLOBAL_MAX)

    def _lan_cand_ok(self, addr, now):
        """Room for one more LAN-lobby candidate from addr's IP (LAN_CAND_IP_MAX each, LAN_CAND_MAX in all)."""
        return self._rate_ok(self.lan_starts, addr[0], now, LAN_CAND_WINDOW_S, LAN_CAND_IP_MAX, LAN_CAND_MAX)

    # -- HELLO: first contact (Diffie-Hellman, only to our find's candidate) or proof of a token we hold --

    def _first_candidate(self, addr, ext_port):
        lan = ipaddress.ip_address(addr[0]).is_private
        for c in self.cands:
            if c.addr == addr or (lan and c.lan_target and c.lan_target == ext_port):
                return c        # the matchmaker's answer, or that helper on our own LAN (one NAT, no hairpin)
        return None

    def _pair_key(self, pub, hid):
        shared = pow(pub, self.dh_x, DH_P).to_bytes(DH_LEN, "big")
        return hashlib.sha256(b"sbl2 pair" + shared + min(hid, self.hid) + max(hid, self.hid)).digest()

    def _verify_hello(self, key, hid, head, mac):
        return key is not None and hmac.compare_digest(_mac(key, b"hello", hid, head)[:HELLO_MAC], mac)

    def _vouch_for(self, hid, head, mac):
        now = self.clock()
        for v in self.vouched:
            if now < v.until and v.hid in (None, hid) and self._verify_hello(v.token, hid, head, mac):
                return v
        return None

    def _on_hello(self, hid, addr, body, now):
        if len(body) < 22:
            if not self._ignoring(addr, now):
                self._strike(addr, now, "a HELLO too short")
            return
        ver, flags, target, ext_port = struct.unpack(">BBHH", body[:6])
        if target and (self.ext is None or target != self.ext[1]):
            return                      # a LAN broadcast for another helper
        first, reply = flags & HELLO_FIRST, flags & HELLO_REPLY
        n, echo = body[6:14], body[14:22]
        off = 22 + (DH_LEN if first else 0)
        if len(body) != off + HELLO_MAC or n == NO_NONCE:
            if not self._ignoring(addr, now):
                self._strike(addr, now, "a malformed HELLO")
            return
        head, mac = body[:off], body[off:]
        p = self.peers.get(hid)
        live = p if p is not None and p.state != "gone" else None
        h = self.hs.get(hid)
        keys = self._tokens(hid)
        key = next((k for k in keys if self._verify_hello(k, hid, head, mac)), None)
        authed = key is not None
        key = key or (keys[0] if keys else None)
        if not authed and first:
            cand = self._first_candidate(addr, ext_port)
            if live is not None:
                if cand is not None:
                    self._resolve(live)     # the find reached a player already linked: no second link
                return
            if cand is None and self._ignoring(addr, now):
                return                      # struck out; a find of ours to it still gets through (cand)
            if cand is None and self._lan_ok(addr, flags, echo):
                if not self._lan_cand_ok(addr, now):
                    self.stats["lan_capped"] += 1
                    self._refuse("LAN first contacts arriving too fast", addr)
                    return
                cand = Candidate(addr, now, lobby=True)
                if echo == self.lan_n:
                    cand.n = self.lan_n         # an answer to our announce: it echoes the announce's nonce
                self.cands.append(cand)
            if cand is None:
                self._refuse("first contact, but not from the player our find is reaching", addr)
                return
            pub = int.from_bytes(body[22:22 + DH_LEN], "big")
            if not 1 < pub < DH_P - 1:
                self._refuse("bad first-contact key", addr)
                self._strike(addr, now, "a bad first-contact key")     # struck only from a LAN address (lan_target)
                return
            if h is None or h.pub != pub:
                if not self._dh_ok(addr, now):
                    self.stats["dh_capped"] += 1
                    self._refuse("first contacts arriving too fast", addr)
                    return
                h = self.hs[hid] = Handshake(self._pair_key(pub, hid), cand.n, pub=pub, until=now + PENDING_S)
                h.lan = cand.addr != addr
            key = h.key
            authed = self._verify_hello(key, hid, head, mac)
            if echo != NO_NONCE and not authed:
                self._refuse("first-contact reply that does not match", addr)
                self._strike(addr, now, "a first-contact reply that does not match")   # as above: lan_target only
                return
        elif not authed and key is None:
            v = self._vouch_for(hid, head, mac)
            if v is None:
                if not self._ignoring(addr, now):
                    self._refuse("no token we issued or were vouched", addr)
                    self._strike(addr, now, "a HELLO with no token of ours")
                return
            if self.clock() < self.hung_up.get(hid, 0):
                self._refuse("introduced, but we hung up on it", addr)
                return
            authed, key, v.hid = True, v.token, hid
            if h is None or h.key != key:
                h = self.hs[hid] = Handshake(key, v.n, vouch=v, until=v.until)
        elif not authed:
            if not self._ignoring(addr, now):
                self._refuse("wrong token for %s" % hid.hex()[:8], addr)
                self._strike(addr, now, "a HELLO with the wrong token")
            return
        if h is None or h.key != key:
            h = self.hs[hid] = Handshake(key)
        if live is not None and authed and live.sess_nonces == (n, echo):
            if not reply:               # its copy of our session's HELLO went missing
                self._hello(addr, echo, n, key, reply=True)
            if self.find and self._first_candidate(addr, ext_port):
                self._resolve(live)
            return
        if authed and echo == h.n:
            self._establish(hid, addr, h, n, ext_port, ver, reply, now)
            return
        self._hello(addr, h.n, n, key, first=h.pub is not None)

    def _establish(self, hid, addr, h, theirs, ext_port, ver, reply, now):
        """hid proved the token on a HELLO answering our nonce: a new session (a new link, or a rekey)."""
        mine = h.n
        lo, hi = (mine, theirs) if self.hid < hid else (theirs, mine)
        sess = _mac(h.key, b"session", lo, hi)
        p = self.peers.get(hid)
        if p is not None and p.state != "gone":
            log.info("%s: new session (its helper restarted, or we did)", p.label())
            if p.state == "lost":
                p.state, p.since = "linked", now
                self._back(p)
        else:
            if self.full():
                log.info("HELLO from %s:%d refused: %d peers already", addr[0], addr[1], MAX_PEERS)
                return
            if p is not None:
                del self.peers[hid]
            p = self.peers[hid] = Peer(self._new_idx(), hid, addr, now, h.key)
            r = self.recent.get(hid)
            if h.pub is not None:
                p.found = p.intro_due = True
                p.gen = self.gen if self.find else 0
                if r is not None:
                    log.info("first contact again from %s: its old token and played mark are dropped", hid.hex()[:8])
                log.info("linked to %s (helper ver %d%s)", p.label(), ver, ", via LAN broadcast" if h.lan else "")
                self._resolve(p)
                self._lobby_linked(p)
            elif h.vouch is not None:
                p.vouched_by, p.name = h.vouch.by, h.vouch.name
                self.adopt_name(p, h.vouch.name)
                self.lan_tries.pop(h.vouch.addr[1], None)
                if h.vouch in self.vouched:
                    self.vouched.remove(h.vouch)
                by = self.peers.get(h.vouch.by)
                log.info("introduced link to %s (vouched for by %s)", p.label(), by.label() if by else h.vouch.by.hex())
            else:
                if r is not None:
                    p.name, p.played = r["name"], r["played"]
                self.stats["relinks"] += 1
                log.info("relinked to recent peer %s (helper ver %d%s)", p.label(), ver,
                         "; played with before" if p.played else "")
        p.sess, p.sess_nonces, p.ver = sess, (theirs, mine), ver
        p.tx_ctr = p.rx_max = p.rx_mask = 0
        p.addr, p.last_rx, p.ext_port = addr, now, ext_port
        self.hs[hid] = Handshake(h.key)  # a fresh nonce: a replay of this exchange proves nothing
        self._save_state()
        if not reply:
            self._hello(addr, mine, theirs, h.key, reply=True)
        self._info(p)

    # -- introductions (design 3): only players we have played with, only to a newcomer our find reached --

    def mark_played(self, p):
        if not p.played:
            p.played = True
            log.info("played with %s: it may now be introduced to newcomers", p.label())
            self._save_state()

    def _introduce(self, n):
        """An older helper (no member list) is introduced the version 5 way: to the players we played with."""
        if n.members is not None:
            return
        friends = [q for q in self.listed() if q is not n and q.played and q.state == "linked" and q.sess]
        for q in friends[:MAX_PEERS - 1]:
            if not self._intro_pair(n, q):
                continue
            log.info("introduced %s to %s (played with them), and them to it", n.label(), q.label())

    def _intro_addr(self, to, about):
        """Where to reaches about, or None while we cannot say."""
        addr = about.addr
        if _private(addr[0]) and not _private(to.addr[0]):
            if not (self.ext and about.ext_port):
                return None
            addr = (self.ext[0], about.ext_port)    # a helper on our LAN, as the outside reaches it
        return addr

    def _intro_pair(self, a, b):
        """Introduce a and b to each other; nothing is sent unless both halves can be (half is a 30 s dead end)."""
        if self._intro_addr(a, b) is None or self._intro_addr(b, a) is None:
            return False
        token = os.urandom(TOKEN_LEN)
        self._send_intro(a, b, token)
        self._send_intro(b, a, token)
        return True

    def _send_intro(self, to, about, token):
        addr = self._intro_addr(to, about)
        if addr is None:
            return False
        salt = os.urandom(8)
        pad = _mac(to.sess, b"intro", salt)
        nm = self.shown_name(about).encode("ascii", "replace")[:12]
        body = (salt + bytes(a ^ b for a, b in zip(token, pad)) + socket.inet_aton(addr[0]) +
                struct.pack(">H", addr[1]) + bytes([len(nm)]) + nm)
        for _ in range(3):
            self._send(D_INTRO, body, to)
        self.stats["intro_tx"] += 1
        return True

    def _on_intro(self, p, body, now):
        if len(body) < 47 or self.out_of_lobby():
            return
        if not (p.members is not None or p.played or (p.found and now - p.since < INTRO_WINDOW_S)):
            log.info("introduction from %s ignored: not a player we have played with", p.label())
            return
        pad = _mac(p.sess, b"intro", body[:8])
        token = bytes(a ^ b for a, b in zip(body[8:40], pad))
        addr = (socket.inet_ntoa(body[40:44]), struct.unpack(">H", body[44:46])[0])
        name, _ = _lenstr(body, 46, 12)
        if name is None or any(v.token == token for v in self.vouched):
            return
        owner = next((q for q in self.peers.values() if q.addr == addr and q.state == "linked"), None)
        if owner is not None:
            key = ("intro of " + _ascii(name), addr)        # two helpers behind one public address on one port
            shown = _ascii(name).upper()
            same = owner.name and (shown == owner.name.upper() or shown.startswith(owner.name.upper() + "-"))
            if not same and self._log_once(key, now, INTRO_LOG_S):               # re-sent: once
                log.info("introduction of %s at %s:%d ignored: that address is already %s's (two helpers behind one "
                         "public address on one UDP port? give one its own --udp-port and forward it)",
                         _ascii(name), addr[0], addr[1], owner.label())
            return
        if self.full():
            log.info("introduction from %s to %s ignored: %d peers already", p.label(), _ascii(name), MAX_PEERS)
            return
        self.stats["intro_rx"] += 1
        self.vouched = [v for v in self.vouched if now < v.until][-(MAX_PEERS - 1):] + [
            Vouch(token, addr, _ascii(name), p.hid, now)]
        log.info("%s introduced %s at %s:%d", p.label(), _ascii(name), addr[0], addr[1])

    def _new_idx(self):
        used = {p.idx for p in self.peers.values()}
        while self.next_idx in used or self.next_idx in (0, 0xFF):
            self.next_idx = self.next_idx % 254 + 1
        idx = self.next_idx
        self.next_idx = idx % 254 + 1
        return idx

    def _on_info(self, p, body):
        if len(body) < 13:
            return
        _seq, where, game, epoch = struct.unpack(">IBII", body[:13])
        name, off = _lenstr(body, 13, 12)
        title, off = _lenstr(body, off, TITLE_MAX)
        if name is None or title is None:
            return
        n = body[off] if off < len(body) else 0
        if off + 1 + 8 * n > len(body):
            return
        ready = {bytes(body[off + 1 + 8 * i:off + 9 + 8 * i]) for i in range(n)}
        off += 1 + 8 * n
        partner = bytes(body[off:off + 8]) if off + 8 <= len(body) else NO_HID
        pick = struct.unpack(">I", body[off + 8:off + 12])[0] if off + 12 <= len(body) else 0
        off += 12
        if off + 25 <= len(body):
            lflags, absent = body[off], struct.unpack(">H", body[off + 1:off + 3])[0]
            ext_ip = socket.inet_ntoa(body[off + 3:off + 7])
            ask = bytes(body[off + 7:off + 15])
            want, want_t, ggen = struct.unpack(">IIB", body[off + 15:off + 24])
            m = body[off + 24]
            if off + 25 + 8 * m > len(body):
                return
            p.members = {bytes(body[off + 25 + 8 * i:off + 33 + 8 * i]) for i in range(m)}
            at = off + 25 + 8 * m
            if at + 10 <= len(body):    # its stamp, our echoed one and its hold: a round trip
                now = self.clock()
                theirs, echo, hold = struct.unpack(">IIH", body[at:at + 10])
                p.echo, p.echo_at = theirs, now
                x = (self._ms(now) - echo - hold) & 0xFFFFFFFF
                if echo and x < 60000:
                    p.rtt = x / 1000.0 if p.rtt is None else 0.8 * p.rtt + 0.2 * x / 1000.0
                    p.rtt_samples.append((now, x / 1000.0))
            p.xflags = body[at + 10] if at + 11 <= len(body) else 0
            ext_port = struct.unpack(">H", body[at + 11:at + 13])[0] if at + 13 <= len(body) else 0
            p.ext_port = ext_port or p.ext_port
            p.lflags, p.absent = lflags, absent
            p.ext_ip = ext_ip if ext_ip != "0.0.0.0" else None
            p.ask = ask if ask != NO_HID else None
            p.want, p.want_t, p.games_gen = want, want_t, ggen
        else:                           # an older helper: its ready_for is its READY in its own game
            p.members, p.lflags, p.absent, p.ext_ip, p.xflags = None, 0, ABSENT_NEVER, None, 0
            p.ask = self.hid if self.hid in ready else (next(iter(ready)) if ready else None)
            p.want = game if self.hid in ready else 0
        if p.ask != self.hid:
            p.hide_ask = False
        self.stats["info_rx"] += 1
        name, title = _ascii(name), _ascii(title)
        they = self.hid in ready
        if (name, where, game, title, partner, they, pick) != (p.name, p.where, p.game, p.title, p.partner,
                                                               self.hid in p.ready_for, p.pick):
            what = {W_CONNECTING: "connecting", W_SWITCHBOARD: "in the switchboard" if game else "in a menu",
                    W_AWAY: "away",
                    W_PLAYING: "playing with us" if partner == self.hid else "playing with someone else"}
            log.info("%s: %s %s %08X %r%s%s", p.label(), name, what.get(where, where), game, title,
                     "; picked %08X" % pick if pick else "", "; ready to start with us" if they else "")
        p.name, p.where, p.game, p.title, p.pick = name, where, game, title, pick
        p.ready_for, p.epoch, p.partner = ready, epoch, partner
        pt = self.patch
        if pt and pt.hid == p.hid:
            if where == W_PLAYING and partner == self.hid:
                pt.peer_joined = True
                if pt.active:
                    self.mark_played(p)
            elif pt.peer_joined and pt.held_since is not None:
                self._end_held("it left the game")
            elif pt.peer_joined and pt.active and not pt.peer_left:
                pt.peer_left = True
                self.on_game_over(pt.game, "%s left the game" % p.label())
        if pt and not pt.active and pt.hid == p.hid and not self._they_ready(p):
            self.end_patch("it is no longer ready")
        self._adopt_want(p)
        if (p.members is not None and not p.lflags & L_PLAIN and p.games_have != p.games_gen and
                self.clock() - p.games_asked > GAMES_ASK_S):
            p.games_asked = self.clock()
            self._send(D_GAMES_Q, bytes([p.games_gen & 0xFF]), p)
        if p.lflags & L_PLAIN:
            p.games, p.games_have = None, p.games_gen
        self._update_ready()
        self._try_match()

    # -- game lists between peers: the online folder's, asked for when INFO shows a new one --

    def _on_games_q(self, p, body):
        gen, games, plain = self.games_source()
        games = [] if plain else list(games)
        for start in range(0, max(1, len(games)), GAMES_ROWS):
            part = games[start:start + GAMES_ROWS]
            rows = b"".join(struct.pack(">I", g) + _pack_str(t, TITLE_MAX) for g, t in part)
            self._send(D_GAMES, struct.pack(">BHHB", gen & 0xFF, len(games), start, len(part)) + rows, p)

    def _on_games(self, p, body):
        if len(body) < 6:
            return
        gen, total, start, n = struct.unpack(">BHHB", body[:6])
        off, part = 6, []
        for _ in range(n):
            if off + 5 > len(body):
                return
            g = struct.unpack(">I", body[off:off + 4])[0]
            t, off = _lenstr(body, off + 4, TITLE_MAX)
            if t is None:
                return
            part.append((g, _ascii(t)))
        if p.games_part.get("gen") != gen:
            p.games_part = {"gen": gen}
        p.games_part[start] = part
        got = sum(len(v) for k, v in p.games_part.items() if k != "gen")
        if got >= total:
            p.games = {g: t for k, v in p.games_part.items() if k != "gen" for g, t in v}
            p.games_have, p.games_part = gen, {}
            log.info("%s: %d game%s in its online folder", p.label(), len(p.games), "" if len(p.games) == 1 else "s")

    # -- ready, the match latch (design 4, decision 4) and the relay --

    def _peer_by_idx(self, idx):
        for p in self.peers.values():
            if p.idx == idx and p.state != "gone":
                return p
        return None

    def ready(self, idx, game):
        """A Saturn before version 5: ask p and pick our current game in one step. 0, or the E_ code."""
        p = self._peer_by_idx(idx)
        if p is None or p.state != "linked":
            return E_NO_PEER
        if game != self.local["game"]:
            return E_OTHER_GAME
        if self.patch:
            return E_BUSY
        if self.ask != p.hid or self.want != game:
            self.ask = p.hid
            self.want, self.want_until, self.want_launch, self.want_pick = game, None, False, False
            log.info("READY for %s in %08X", p.label(), game)
            self._update_ready()
            self._info_all()
        self._try_match()
        return 0

    def unready(self):
        if self.patch:
            return E_BUSY
        if self.ask is not None:
            log.info("ask cancelled")
        self._set_ask(None, None)
        self.clear_ready("UNREADY")
        return 0

    def clear_ready(self, why, forget=False):
        """A pending start ends (MY_GAME, HELLO, UNREADY, call end); forget: the ask and pick go too (a Saturn
        before version 5, whose READY was for one game)."""
        if self.patch and not self.patch.active:
            self.end_patch(why)
        if forget and (self.ask or self.want):
            log.info("ready cleared (%s)", why)
            self.ask, self.want, self.want_until, self.want_launch = None, 0, None, False
        elif self.ready_for is not None:
            log.info("ready cleared (%s)", why)
        self.ready_for = None
        self.go_sent = None
        self.epoch += 1
        self._update_ready(quiet=True)
        self._info_all()

    def _they_ready(self, p):
        """p chose to start its game with us, or is already in that game with us."""
        if p.state != "linked":
            return False
        return (p.where == W_SWITCHBOARD and self.hid in p.ready_for) or (p.where == W_PLAYING and p.partner == self.hid)

    def _go_body(self, game, mine, theirs, nonce):
        return struct.pack(">IIII", game, mine, theirs, nonce)

    def _send_go(self, p, body, reply=False):
        self._send(D_GO, body + bytes([GO_REPLY if reply else 0]), p)
        self.stats["go_tx"] += 1

    def _try_match(self):
        if self.patch or self.ready_for is None or self.local["where"] != W_SWITCHBOARD:
            return
        p = self.peers.get(self.ready_for)
        game = self.local["game"]
        if p is None or not self._they_ready(p) or p.game != game:
            self.go_sent = None
            return
        key = (p.hid, game, self.epoch, p.epoch)
        now = self.clock()
        if self.go_sent is None or self.go_sent[0] != key:
            self.go_sent = [key, struct.unpack(">I", os.urandom(4))[0] | 1, now]
        if now >= self.go_sent[2]:
            self.go_sent[2] = now + GO_RESEND_S
            self._send_go(p, self._go_body(game, self.epoch, p.epoch, self.go_sent[1]))
        g = p.go
        if g and g[0] == game and g[2] == self.epoch and g[1] == p.epoch:
            self._commit(p, game, self.go_sent[1], g[3])

    def _commit(self, p, game, mine, theirs):
        master = (mine, self.hid) > (theirs, p.hid)
        seed = mine if master else theirs
        body = self._go_body(game, self.epoch, p.epoch, mine)
        self.patch = Patch(p.hid, p.idx, p.name, game, master, seed, (mine ^ theirs) or 1, body)
        self.patch.theirs = theirs
        self.go_sent = None
        self._send_go(p, body)
        log.info("match with %s in %08X: %s, seed %08X, relay %08X; START waits for our Saturn's POLL", p.label(),
                 game, "master" if master else "slave", seed, self.patch.pid)

    def _on_go(self, p, body):
        if len(body) < 16:
            return
        g = struct.unpack(">IIII", body[:16])
        pt = self.patch
        if pt and pt.hid == p.hid:
            if g[3] == pt.theirs and not body[16:17] == bytes([GO_REPLY]):
                self._send_go(p, pt.my_go, reply=True)  # it has not seen ours yet; a reply is never answered
            return
        p.go = g
        self._try_match()

    def start_body(self):
        """START for our Saturn's POLL while a match waits for its GO, else None."""
        pt = self.patch
        if not pt or pt.active:
            return None
        nm = pt.name.encode("ascii", "replace")[:12]
        return struct.pack(">BIBI", pt.idx, pt.game, int(pt.master), pt.seed) + nm + bytes(12 - len(nm))

    def go(self, idx, game):
        pt = self.patch
        if not pt or pt.active or pt.idx != idx or pt.game != game or pt.hid not in self.peers:
            return False
        pt.active = True
        self.ready_for = None
        p = self.peers[pt.hid]
        self.want_done_t = max(self.want_t, p.want_t, self.want_done_t)
        self.want, self.want_until, self.want_launch = 0, None, False      # the pick is used up
        if pt.peer_joined:
            self.mark_played(self.peers[pt.hid])
        log.info("relay %08X to %s begins (our Saturn's GO)", pt.pid, self.peers[pt.hid].label())
        self.set_local(where=W_PLAYING, partner=pt.hid)
        return True

    def flush_early(self):
        pt = self.patch
        if pt and pt.active and pt.early:
            data, pt.early = bytes(pt.early), bytearray()
            if not self.deliver(data):
                pt.dropped += len(data)

    def relay_out(self, data):
        """Our Saturn's bytes to the patched peer; dropped (and counted) when there is none."""
        pt = self.patch
        p = self.peers.get(pt.hid) if pt and pt.active else None
        if p is None or p.state == "gone":
            self.stats["relay_dropped"] = self.stats.get("relay_dropped", 0) + len(data)
            return
        for i in range(0, len(data), DATA_CHUNK):
            chunk = bytes(data[i:i + DATA_CHUNK])
            pt.hist.appendleft((pt.tx_seq, chunk))
            pt.tx_seq += 1
            pt.tx_bytes += len(chunk)
            body = struct.pack(">I", pt.pid) + b"".join(struct.pack(">IH", q, len(c)) + c for q, c in pt.hist)
            for _ in range(2):
                self._send(D_DATA, body, p)
            self.stats["data_tx"] += 2

    def _on_data(self, p, body):
        if len(body) < 4:
            return
        pid = struct.unpack(">I", body[:4])[0]
        entries, off = [], 4
        while off + 6 <= len(body):
            q, n = struct.unpack(">IH", body[off:off + 6])
            if off + 6 + n > len(body):
                break
            entries.append((q, bytes(body[off + 6:off + 6 + n])))
            off += 6 + n
        pt = self.patch if self.patch and self.patch.pid == pid and self.patch.hid == p.hid else None
        old = self.done.get(pid) if pt is None else None
        if old is not None and old.hid != p.hid:
            old = None
        target = pt or old
        if target is None:
            self.stats["ignored"] += 1
            return
        self.stats["data_rx"] += 1
        for q, payload in sorted(entries):
            if q < target.rx_next:
                continue
            target.lost += q - target.rx_next
            target.rx_next = q + 1
            if old is not None:
                old.late += len(payload)
                old.last_late = self.clock()
            elif pt.active:
                pt.rx_bytes += len(payload)
                if not self.deliver(payload):
                    pt.dropped += len(payload)
            elif len(pt.early) + len(payload) <= EARLY_MAX:
                pt.rx_bytes += len(payload)
                pt.early += payload
            else:
                pt.dropped += len(payload)

    def end_patch(self, why):
        """Ends the relay (or the pending start); returns its game, or 0."""
        pt, self.patch = self.patch, None
        if pt is None:
            return 0
        p = self.peers.get(pt.hid)
        log.info("relay %08X to %s ended (%s): %s", pt.pid, p.label() if p else pt.name, why, pt.summary())
        self.done[pt.pid] = pt
        while len(self.done) > DONE_KEEP:
            self.done.popitem(last=False)
        if pt.active:
            self.local["partner"] = NO_HID
            self._info_all()
            self.on_game_over(pt.game, why)
        return pt.game

    def hold_patch(self, why, tell=True, hang_up=False, lost=False):
        """Our Saturn's call is down mid-game: keep the relay for the game's redial. tell: the peer mirrors it."""
        pt = self.patch
        if not pt or not pt.active or pt.held_since is not None:
            return
        pt.held_since = self.clock()
        if tell:
            pt.drops += 1
            pt.lost_drop = lost
            self._send_hangup(pt)
        log.info("relay %08X held (%s): waiting up to %.0fs for the game to call back", pt.pid, why, HELD_S)
        if hang_up:
            self.hangup()

    def _send_hangup(self, pt):
        p = self.peers.get(pt.hid)
        if p and p.state != "gone":
            for _ in range(3):
                self._send(D_HANGUP, struct.pack(">IHB", pt.pid, pt.drops, int(pt.lost_drop)), p)

    def resume_patch(self):
        """A new local call while the relay is live: the game's redial. Returns the game."""
        pt = self.patch
        if not pt or not pt.active:
            return 0
        p = self.peers.get(pt.hid)
        held = " after %.1fs" % (self.clock() - pt.held_since) if pt.held_since is not None else ""
        pt.held_since = None
        pt.resumes += 1
        log.info("relay %08X to %s: the game called back%s; relay resumed (call-back %d)", pt.pid,
                 p.label() if p else pt.name, held, pt.resumes)
        return pt.game

    def _on_hangup(self, p, body):
        if len(body) < 7:
            return
        pid, n, lost = struct.unpack(">IHB", body[:7])
        pt = self.patch
        if not pt or not pt.active or pt.pid != pid or pt.hid != p.hid or n <= pt.peer_drops:
            return
        pt.peer_drops = n
        if lost and pt.lost_drop:
            pt.lost_drop = False
            log.info("relay %08X: %s dropped its call for the same silence; ours is already down", pid, p.label())
            return
        log.info("relay %08X: %s's call dropped (%d); dropping ours so both games redial", pid, p.label(), n)
        self.hold_patch("its call dropped", tell=False, hang_up=True)

    def _back(self, p):
        pt = self.patch
        if pt and pt.active and pt.hid == p.hid and pt.drops:
            self._send_hangup(pt)       # it may have missed our call dropping while it was lost

    def _end_held(self, why):
        held = self.patch is not None and self.patch.held_since is not None
        self.end_patch(why)
        if held:
            self.set_local(where=W_AWAY, partner=NO_HID)

    def _peer_ended(self, p, why):
        if self.patch and self.patch.hid == p.hid:
            self.end_patch(why)
        if self.ask == p.hid:
            self.ask, self.want, self.want_until, self.want_launch = None, 0, None, False
        if self.ready_for == p.hid:
            self.clear_ready(why)

    def tick(self):
        now = self.clock()
        self.discs.tick(now)
        for c in list(self.cands):
            if now >= c.deadline:
                self.cands.remove(c)
                log.info("candidate %s:%d did not answer HELLO in %.0fs: not a switchboard", c.addr[0], c.addr[1],
                         CANDIDATE_S)
                if c.lobby:
                    if self.look_cand == c.addr:
                        self.look_cand = None   # a dead helper's entry: look again
                    continue
                if self.find and not self.cands:
                    f = self.find
                    self.find = None
                    self.flags = (self.flags & ~(F_FINDING | F_RESULTS)) | F_FIND_NONE
                    if f.role != ROLE_DIRECT and self.ext:
                        threading.Thread(target=self._deregister, args=(f.room, self.ext[0]), daemon=True).start()
                continue
            if now >= c.next_hello:
                c.next_hello = now + HELLO_S
                self._hello(c.addr, c.n, first=True)
                if c.lan_target:
                    self._lan_hello(c.lan_target, c.n, first=True)
        for v in list(self.vouched):
            if now >= v.until:
                self.vouched.remove(v)
                log.info("introduction to %s at %s:%d ended: no link in %.0fs", v.name, v.addr[0], v.addr[1], VOUCH_S)
            elif now >= v.next_hello and v.hid is None:
                v.next_hello = now + HELLO_S
                self._hello(v.addr, v.n, key=v.token)
                if self.ext and v.addr[0] == self.ext[0]:
                    self._vouch_lan(v, now)     # one household: our router may not hairpin
        for hid, h in list(self.hs.items()):
            if h.until is not None and now >= h.until:
                del self.hs[hid]
        if self.refused_lines[2]:
            self._refused_window(now)   # the refused-HELLO lines not logged, once their window ends
        for p in list(self.peers.values()):
            if p.state == "linked" and now - p.last_rx > LOSS_S:
                p.state, p.since = "lost", now
                log.info("lost %s: silent for %.1fs", p.label(), now - p.last_rx)
                self._save_state()
                if self.patch and self.patch.active and self.patch.hid == p.hid:
                    self.hold_patch("peer lost", hang_up=True, lost=True)
                    if self.ready_for == p.hid:
                        self.clear_ready("peer lost")
                else:
                    self._peer_ended(p, "peer lost")
            elif p.state == "lost" and now - p.since > LOST_KEEP_S:
                if self.patch and self.patch.hid == p.hid:
                    self._end_held("peer forgotten")
                del self.peers[p.hid]
                log.info("forgot %s", p.label())
                continue
            elif p.state == "gone" and now - p.since > GONE_KEEP_S:
                del self.peers[p.hid]
                continue
            if p.state != "gone" and now >= p.next_info:
                self._info(p)
        pt = self.patch
        if pt and pt.held_since is not None and now - pt.held_since > HELD_S:
            self._end_held("the game did not call back")
        if self.want and self.want_until is not None and now >= self.want_until:
            log.info("pick %08X expired: both systems did not reach it in %.0f s", self.want, WANT_S)
            self.want, self.want_until, self.want_launch = 0, None, False
            self._update_ready()
        self._relink(now)
        if self.returning and now >= self.returning_until:
            self.set_returning(False)
        self._lobby_tick(now)
        self._mesh(now)
        self.rooms.tick(now)
        self._try_match()
        if self.ls:
            self.ls.tick()
        for pt in self.done.values():
            if pt.late != pt.late_logged and now - pt.last_late > 2.0:
                pt.late_logged = pt.late
                log.info("relay %08X: %d B arrived from the peer after it ended", pt.pid, pt.late)
        if now >= self.next_save:
            self.next_save = now + SAVE_S
            if any(p.state == "linked" for p in self.peers.values()):
                self._save_state()

    def _vouch_lan(self, v, now):
        if now < v.lan_next or v.lan_rounds >= LAN_HELLO_ROUNDS:
            return
        port = v.addr[1]
        if self.lan_tries.get(port, 0) >= LAN_HELLO_MAX:
            return
        busy = [w for w in self.vouched if w is not v and w.hid is None and w.lan_rounds and now < w.lan_next]
        if not v.lan_rounds and len(busy) >= LAN_HELLO_TARGETS:
            return
        v.lan_next, v.lan_rounds = now + LAN_HELLO_S, v.lan_rounds + 1
        if len(self.lan_tries) >= 4 * MAX_PEERS and port not in self.lan_tries:
            self.lan_tries.clear()
        self.lan_tries[port] = self.lan_tries.get(port, 0) + 1
        self._lan_hello(port, v.n, key=v.token)

    def _lan_hello(self, target, n, key=None, first=False):
        """HELLO broadcast on our LAN for the helper whose public port is target (its LAN port may differ)."""
        for port in set(self.lan_ports) | set(self.broadcast_ports) | {target}:
            self._hello((self.lan_addr, port), n, key=key, first=first, target=target)

    def _relink(self, now):
        """HELLO to recent peers we hold no link to (a restart on either side), as the matchmaker's answer would."""
        if self.full():
            return
        held = {p.addr: p for p in self.peers.values() if p.state == "linked"}
        for hid, r in list(self.recent.items()):
            p = self.peers.get(hid)
            if (p is not None and p.state == "linked") or not self._is_recent(hid):
                continue
            addr = p.addr if p is not None else r["addr"]
            if addr in held:
                log.info("recent peer %s forgotten: %s holds its address %s:%d now", hid.hex()[:8],
                         held[addr].label(), addr[0], addr[1])
                self._forget_recent(hid)
                continue
            if now < self.relink_next.get(hid, 0):
                continue
            fast = now - self.started < RELINK_FAST_FOR or (p is not None and now - p.since < RELINK_FAST_FOR)
            self.relink_next[hid] = now + (RELINK_FAST_S if fast else RELINK_SLOW_S)
            h = self.hs.get(hid)
            if h is None or h.key != r["token"]:
                h = self.hs[hid] = Handshake(r["token"])
            self._hello(addr, h.n, key=h.key)

    def _deregister(self, room, ip):
        try:
            self._mm().timeout(room, ip)
            log.info("matchmaker timeout room %s (deregistered)", room)
        except Exception as e:
            log.info("matchmaker timeout room %s failed: %s", room, e)

    # -- the lobby (design 3): look once, then wait in the room so newcomers find us; never while away --

    def set_present(self, present):
        """Our Saturn is (or is no longer) on the helper call and in the switchboard or a relayed game."""
        if present == self.present:
            return
        now = self.clock()
        self.present = present
        if present:
            self.ever_present, self.absent_since, self.gone_left = True, None, False
            self.reconnecting = self.saturn_bye = False
        else:
            self.absent_since, self.hold_said = now, False
            self.reconnecting = not (self.saturn_bye or self.loading or self.returning)
        log.info("our Saturn is %s", "here" if present else "away")
        self._update_ready(quiet=True)
        self._info_all()

    def held_away(self):
        """Our Saturn's call dropped unexpectedly and we are still in its room: held for it to call back."""
        return self.reconnecting and not self.present and self.rooms.mine is not None

    def away_said(self):
        """Held away and silent past RECONNECT_SAY_S: told to peers, left out of starts and of the host's place."""
        return (self.held_away() and self.absent_since is not None and
                self.clock() - self.absent_since >= RECONNECT_SAY_S)

    def set_returning(self, on):
        if on:
            self.returning_until = self.clock() + LOAD_HOLD_S
        if on != self.returning:
            self.returning = on
            log.info("our Saturn %s", "left its game for the room: room, seat and lobby held %.0f s" % LOAD_HOLD_S
                     if on else "is back from its game")
            self._info_all()

    def touch(self):
        self.last_touch = self.clock()
        if self.idle_left:
            self.idle_left = False
            log.info("our Saturn was touched: back to the lobby")

    def set_online(self, on):
        if on == self.online:
            return
        self.online = on
        if on:
            self.idle_left = self.gone_left = False
        log.info("the player went %s", "online" if on else "offline")

    def _playing(self):
        return bool(self.patch and self.patch.active)

    def join_lobby(self):
        self.in_lobby, self.heal_at, self.need_heal = True, None, False
        self.merge_at, self.merge_step = None, 0
        self.lan_n, self.lan_since, self.lan_next = os.urandom(8), self.clock(), self.clock()
        log.info("joining the lobby in room %s", self.room)
        self._start_look("join")
        self._info_all()

    def _start_look(self, kind):
        """match until we reach a helper we are not linked to. A waiting entry is read first and not timed out:
        a timeout is per address and would erase a household member's entry, which this look may be meant to find;
        if ours is the oldest, match hands us ourselves and we skip past it."""
        self.phase, self.look_kind, self.look_cand = "look", kind, None
        self.look_tries = self.look_nobody = 0
        self.look_out = False
        self.look_next = self.clock()
        if self.entry:
            self.mm_plan = ["status"]

    def leave_lobby(self, why):
        """Hang up on every lobby link (household links stay: they carry the stock-session guard)."""
        self.in_lobby, self.phase, self.look_cand, self.heal_at = False, None, None, None
        self.merge_at, self.merge_step = None, 0
        self.rooms.leave_all(why)
        n = 0
        for p in list(self.peers.values()):
            if p.state == "gone" or self._household_peer(p) or (self.patch and self.patch.hid == p.hid):
                continue
            self._bye(p)
            self._peer_ended(p, "we left the lobby")
            del self.peers[p.hid]
            self._forget_recent(p.hid)
            n += 1
        self.cands = [c for c in self.cands if not c.lobby]
        self.vouched = []
        log.info("left the lobby (%s): hung up on %d", why, n)
        self._info_all()

    def relook(self, why):
        if not self.in_lobby or self.phase == "look" or self.mm_plan:
            return
        log.info("looking again (%s)", why)
        self._start_look("refresh")

    def _lan_ok(self, addr, flags, echo):
        """First contact on our LAN while we are in the lobby: an announce, or the answer to ours."""
        return (self.in_lobby and _private(addr[0]) and not self.full() and
                (flags & HELLO_LAN or (echo == self.lan_n and echo != NO_NONCE)))

    def _lan_announce(self, now):
        if now < self.lan_next:
            return
        fast = now - self.lan_since < LAN_FAST_FOR
        self.lan_next = now + (LAN_FAST_S if fast else LAN_SLOW_S)
        for port in sorted(set(self.lan_ports) | {self.port}):
            self._hello((self.lan_addr, port), self.lan_n, first=True, lan=True)

    def _household_peer(self, p):
        return (p.members is not None and p.ext_ip is not None and self.ext is not None and p.ext_ip == self.ext[0]
                and p.state == "linked")

    def _house_ok(self):
        """No household member's Saturn left recently, and we are the one that holds the household's entry."""
        hh = [p for p in self.peers.values() if self._household_peer(p)]
        for p in hh:
            if not p.lflags & L_PRESENT and p.absent < HOUSE_BLOCK_S:
                return False
        holders = [self.hid] + [p.hid for p in hh if p.lflags & L_LOBBY and p.lflags & L_PRESENT and
                                not p.lflags & L_FULL]
        return min(holders) == self.hid

    def _house_blocked(self):
        return any(self._household_peer(p) and not p.lflags & L_PRESENT and p.absent < HOUSE_BLOCK_S
                   for p in self.peers.values())

    def _want_entry(self):
        return (self.in_lobby and self.phase == "listen" and self.present and not self.full() and
                self.ext is not None and self._house_ok())

    def _mm_issue(self, op):
        now = self.clock()
        args = ()
        if op in ("match", "wait"):
            if self.ext is None:
                return
            args = (self.ext[0], self.ext[1])
        elif op in ("status", "timeout"):
            ip = self.entry_ip if op == "timeout" and self.entry_ip else (self.ext[0] if self.ext else None)
            if ip is None:
                return
            args = (ip,)
        if op == "wait":
            self.entry_ip = self.ext[0]
        if op == "status":
            self.next_status = now + POLL_S
        self.mm_issued = now
        self.mm_busy += 1
        self.stats["mm"] += 1
        if self.mm_sync:
            self._mm_run(op, args)
            return
        if self.mm_thread is None:
            self.mm_thread = threading.Thread(target=self._mm_worker, daemon=True)
            self.mm_thread.start()
        self.mm_q.put((op, args))

    def _mm_worker(self):
        while True:
            op, args = self.mm_q.get()
            if op is None:
                return
            self._mm_run(op, args)

    def _mm_run(self, op, args):
        try:
            r = self._stun_blocking() if op == "stun" else getattr(self._mm(), op)(self.room, *args)
            ok = True
        except Exception as e:
            r, ok = "%s: %s" % (type(e).__name__, e), False
        self._post("mm", op, args, ok, r)

    def _stun_blocking(self):
        f = types.SimpleNamespace(stop=threading.Event())
        return self._stun(f)

    def _on_mm(self, op, args, ok, r):
        now = self.clock()
        self.mm_busy -= 1
        if not ok or (op == "stun" and r is None):
            if not self.mm_error:
                log.warning("matchmaker %s room %s failed: %s; trying again in 10 s", op, self.room,
                            r if op != "stun" else "no STUN answer")
            self.mm_error, self.mm_retry_at = True, now + 10.0
            self.mm_plan = []
            if op == "wait":
                self.entry = True       # it may have landed: the next pass times it out or waits again
            return
        self.mm_error = False
        if op == "stun":
            if self.ext and tuple(r) != tuple(self.ext):
                log.info("STUN: mapping moved to %s:%d", r[0], r[1])
                if self.entry:
                    self.mm_plan = ["timeout", "wait"]
            self.ext = tuple(r)
            self.stun_next = now + REWAIT_S[0]
            self._info_all()
        elif op == "wait":
            self.entry = bool(r)
            log.info("matchmaker wait room %s as %s:%d -> %s", self.room, args[0], args[1],
                     "waiting" if r else "refused")
            if r:
                self.next_status = now + POLL_S
                self.next_rewait = now + random.uniform(*REWAIT_S)
                if self.need_heal:
                    self.need_heal, self.heal_at = False, now + random.uniform(*HEAL_S)
        elif op == "timeout":
            self.entry = False
            log.info("matchmaker timeout room %s", self.room)
        elif op == "status":
            if r:
                log.info("matchmaker status room %s -> matched %s:%d", self.room, r[0], r[1])
                self._lobby_cand(tuple(r))
                if "wait" not in self.mm_plan:
                    self.mm_plan.append("wait")     # popped from the queue: back to the end of it at once
        elif op == "match":
            log.info("matchmaker match room %s -> %s", self.room, "%s:%d" % tuple(r) if r else "nobody waiting")
            if self.phase != "look":
                return
            if not r:
                self.look_nobody += 1
                if self.look_kind == "join" and self.look_nobody < 2:
                    self.look_next = now + LOOK_RETRY_S
                else:
                    self._end_look(nobody=True)
            elif self.ext and tuple(r) == tuple(self.ext):
                self.entry = False          # our own entry, popped: past it is the next waiter
                self.look_next = now
            elif self._lobby_cand(tuple(r)):
                self.look_cand = tuple(r)
            elif self.look_kind == "join":
                self._end_look()            # a helper we already have: we are in its lobby
            else:
                self.look_next = now        # a member we already have, popped: try the next one

    def _end_look(self, nobody=False):
        if self.phase != "look":
            return
        self.need_heal = nobody and self.look_kind == "join"
        if self.look_kind == "heal":
            if self.look_out:                   # it reached another clique: the ladder is done
                self.merge_at, self.merge_step = None, 0
            elif self.merge_step < MERGE_STEPS:  # only our own clique (or nobody): another clique may be out there
                self.merge_at = self.clock() + random.uniform(*MERGE_S) * 2 ** self.merge_step
                self.merge_step += 1
        self.phase, self.look_kind, self.look_cand = "listen", None, None

    def _lobby_cand(self, addr):
        """True if addr is new to us and we are now saying HELLO to it."""
        for p in self.active():
            if p.addr == addr or (p.ext_ip == addr[0] and p.ext_port == addr[1]):
                return False
        if any(c.addr == addr for c in self.cands):
            return True
        lan = addr[1] if self.ext and addr[0] == self.ext[0] else 0     # same public address: no hairpin assumed
        self.cands.append(Candidate(addr, self.clock(), lan, lobby=True))
        return True

    def _lobby_linked(self, p):
        self.cands = [c for c in self.cands if not (c.lobby and (c.addr == p.addr or (c.lan_target and
                                                                                      c.lan_target == p.ext_port)))]
        if self.phase == "look" and self.look_cand is not None:
            self.look_out = True
            self._end_look()

    def _lobby_tick(self, now):
        if self.ls and self.ls.active:
            self.last_touch = now           # a lockstep game sends no POLLs: playing it is not being idle
        if not self.lobby_on:
            return
        if self.in_lobby:
            why = None
            if not self.online:
                why = "the player went offline"
            elif self.touch_counts and now - self.last_touch >= IDLE_LEAVE_S and self.rooms.room() is None:
                # a room member waiting for friends stays: idleness shows, it never drops a seat from a start
                why, self.idle_left = "idle for %.0f minutes" % (IDLE_LEAVE_S / 60), True
            elif (not self.present and not self._playing() and self.absent_since is not None and
                  now - self.absent_since >= (LOAD_HOLD_S if self.loading or self.returning or self.held_away()
                                              else GONE_LEAVE_S)):
                why, self.gone_left = "our Saturn has been away %.0f minutes" % ((now - self.absent_since) // 60), True
            elif (not self.present and (self.loading or self.returning or self.held_away()) and
                  self.absent_since is not None and
                  not self.hold_said and
                  now - self.absent_since >= GONE_LEAVE_S):
                self.hold_said = True
                log.info("our Saturn has been away %.0f minutes, %s: its room and seat are held up to %.0f minutes",
                         GONE_LEAVE_S / 60, "reconnecting" if self.held_away() else "loading", LOAD_HOLD_S / 60)
            if why:
                self.leave_lobby(why)
        elif self.online and self.present and not self.idle_left and not self.gone_left:
            self.join_lobby()
        if self.in_lobby:
            self._lan_announce(now)
        if self.mm_busy:
            return
        if self.entry and not (self.in_lobby and self.present and not self._house_blocked()):
            self.mm_plan = []
            self._mm_issue("timeout")       # never stay waiting while away: a stock wait may follow
            return
        if self.mm_retry_at is not None:
            if now < self.mm_retry_at:
                return
            self.mm_retry_at = None
        if now - self.mm_issued < MM_GAP_S:
            return
        if self.mm_plan:
            if self.mm_plan[0] != "status" or self.next_status is None or now >= self.next_status:
                self._mm_issue(self.mm_plan.pop(0))
            return
        want = self._want_entry()
        if self.entry and not want and self.phase != "look":
            if not self._house_ok():
                self.entry = False      # a household member holds it now; its wait replaced ours
                log.info("the household's lobby entry is held by another helper")
            else:
                self._mm_issue("timeout")
            return
        if not self.in_lobby:
            return
        if self.stun_host and (self.ext is None or (self.stun_next is not None and now >= self.stun_next and
                                                    not self.entry)):
            self._mm_issue("stun")
            return
        if self.ext is None:
            return
        if self.phase == "look":
            if self.look_cand is not None or now < self.look_next:
                return
            tries = LOOK_TRIES
            if self.look_kind == "heal":        # past every member of our own clique popped first
                tries = min(max(LOOK_TRIES, sum(1 for q in self.active() if q.state == "linked") + 1), MAX_PEERS + 1)
            if self.look_tries >= tries or self.full():
                self._end_look()
            else:
                self.look_tries += 1
                self._mm_issue("match")
                return
        if want and not self.entry:
            self._mm_issue("wait")
            return
        if not self.entry:
            return
        if self.heal_at is not None and now >= self.heal_at:
            self.heal_at = None
            self._start_look("heal")
        elif self.merge_at is not None and now >= self.merge_at:
            self.merge_at = None
            self._start_look("heal")
        elif now >= self.next_rewait:
            if self.stun_host:
                self.stun_next = now
            self._start_look("refresh")
        elif now >= self.next_status:
            self._mm_issue("status")

    def _mesh(self, now):
        """Introduce every two of our peers that are not linked to each other, if we are the lowest helper id
        linked to both (so one helper does it). Lists come in INFO; an older helper has none and is left out."""
        ps = [q for q in self.peers.values() if q.state == "linked" and q.sess and q.members is not None and
              not q.lflags & (L_FULL | L_LEFT)]
        for i, a in enumerate(ps):
            for b in ps[i + 1:]:
                key = (min(a.hid, b.hid), max(a.hid, b.hid))
                if b.hid in a.members or a.hid in b.members:
                    self.intro_seen.pop(key, None)
                    continue
                if min((a.members & b.members) | {self.hid}) != self.hid:
                    continue
                if now - self.intro_seen.setdefault(key, now) < MESH_SETTLE_S:
                    continue                # lists lag a second: another introduction may already be landing
                if now - self.intro_sent.get(key, -1e9) < MESH_RETRY_S:
                    continue
                if self._intro_pair(a, b):
                    self.intro_sent[key] = now
                    log.info("introduced %s and %s", a.label(), b.label())
        if len(self.intro_sent) + len(self.intro_seen) > 4 * MAX_PEERS * MAX_PEERS:
            self.intro_sent = {k: t for k, t in self.intro_sent.items() if now - t < MESH_RETRY_S}
            self.intro_seen = {}

    def next_due(self):
        now = self.clock()
        due = [p.next_info for p in self.peers.values() if p.state != "gone"]
        due += [c.next_hello for c in self.cands] + [c.deadline for c in self.cands]
        due += [v.next_hello for v in self.vouched if v.hid is None] + [v.until for v in self.vouched]
        if self.peers or self.recent or self.lobby_on:
            due.append(now + 0.25)
        if self.ls and self.ls.next_due() is not None:
            due.append(now + self.ls.next_due())
        return max(0.0, min(due) - now) if due else None

    def close(self):
        self.udp.close()
        self.wake_r.close()
        self.wake_w.close()


# -- lockstep: the Saturn's byte stream, the host's relay, a seat's feed, and the session between helpers --

def ls_chk(data):
    c = 0x5A
    for b in data:
        c = (((c << 1) | (c >> 7)) & 0xFF) ^ b
    return c


def ls_up(run, pad, info=0, width=1, v2=False, lead=None):
    """The Saturn's packet for one run of the game's input step: its pad as sampled then (high byte first). v2 (A6): the
    hook sends a run only when its pad changed or every few runs; a run it skipped had the pad of the run before.
    lead (A4, a hook that took LS_RATE): LEAD, the byte before the check."""
    body = bytes([run & 0xFF]) + (pad & ((1 << 8 * width) - 1)).to_bytes(width, "big") + bytes([info & 0xFF])
    if lead is not None:
        body += bytes([lead & 0xFF])
    sync = LS_UPSYNC3 if lead is not None else LS_UPSYNC2 if v2 else SYNC
    return bytes([sync]) + body + bytes([ls_chk(body)])


def ls_rate(frame, runs):
    """The hook sends a run every `runs` runs (1, or LS_UPK) and its packets start A4 from then on."""
    body = bytes([frame & 0xFF, runs])
    return bytes([LS_RATE]) + body + bytes([ls_chk(body)])


def ls_reset():
    """The hook resets its console (a v3 hook whose LEAD has LS_LEAD_RESET)."""
    body = b"RS"
    return bytes([LS_RESET]) + body + bytes([ls_chk(body)])


def ls_pad_reset(pkt):
    """A packet ending in A9 gets a 00 after it: a hook that skips the packet takes the A9 as RESET's first byte and
    the byte after it as RESET's second, so the next packet's sync would be lost (every go-back from there, too)."""
    return pkt + b"\x00" if pkt[-1] == LS_RESET else pkt


def ls_span(frame, n):
    """n bundles from frame on, each the same as the one before it (a v2 hook)."""
    body = bytes([frame & 0xFF, n])
    return bytes([LS_SPAN]) + body + bytes([ls_chk(body)])


def ls_down(frame, prev, cur, width=1):
    """A bundle as the hook takes it: frame low byte, a mask of the seats whose pad changed (seats 1-8, then 9-12
    in a second byte when there are more than 8), then those pads. prev and cur are rows: width bytes per seat."""
    mask, pads, seats = 0, bytearray(), len(cur) // width
    for i in range(seats):
        a, b = prev[i * width:(i + 1) * width], cur[i * width:(i + 1) * width]
        if a != b:
            mask |= 1 << i
            pads += b
    body = bytes([frame & 0xFF, mask & 0xFF] + ([mask >> 8] if seats > 8 else [])) + bytes(pads)
    return bytes([SYNC]) + body + bytes([ls_chk(body)])


def ls_pad(b, width=1):
    """A pad the game takes as a pad. One byte (Saturn Bomberman): all four directions at once is its mark for no
    pad, except LS_SYNC itself; nobody sends LS_ABSENT. Two bytes (Guardian Heroes) and a transport slot: as sent."""
    if width >= 2:
        return b & ((1 << 8 * width) - 1)
    return b & 0x3F if b & 0xF0 == 0xF0 and b != LS_SYNC[1] else b & 0xFF


def ls_row(pads, width):
    return b"".join(p.to_bytes(width, "big") for p in pads)


def ls_start_seed(seats, width=1):
    return LS_MAGIC << 16 | seats << 8 | width


def ls_session_seed(sid):
    """The game's RNG seed for a session: every seat derives the same one from the session id."""
    return zlib.crc32(struct.pack(">I", sid)) or 1


class LsRecorder:
    """The bundles a host sends, as an lsrec file (notes/design.md, *Recorded inputs*): "lsrec 1 seats S width W", then
    "# seed XXXXXXXX" (the session seed the game played with, when known), "FRAME HEX" whenever the bundle differs from
    the one before (it holds until the next line), and "end N"."""

    def __init__(self, path, seats, width, seed=None):
        self.f = open(path, "w")
        self.f.write("lsrec 1 seats %d width %d\n" % (seats, width))
        if seed is not None:
            self.f.write("# seed %08X\n" % seed)
        self.prev, self.n = None, 0

    def add(self, frame, row):
        if frame != self.n:
            return
        self.n += 1
        if row != self.prev or not self.n % LS_DIGEST_EVERY:      # a checkpoint line: a file cut short ends there
            self.f.write("%d %s\n" % (frame, row.hex()))
            self.prev = row
        if not self.n % LS_DIGEST_EVERY:
            self.f.flush()

    def close(self):
        if self.f.closed:
            return
        self.f.write("end %d\n" % self.n)
        self.f.close()


def ls_rec_seed(path):
    """The session seed an lsrec file was played with ("# seed XXXXXXXX" among its first lines), or None (an older
    file: its seed was ls_session_seed of the recording's session id, which its name may give)."""
    with open(path) as f:
        for _ in range(8):
            w = f.readline().split()
            if len(w) == 3 and w[:2] == ["#", "seed"]:
                return int(w[2], 16)
    return None


def ls_rec_load(path):
    """(seats, width, [bundle per frame]) of an lsrec file; one with no end line holds the frames to its last line."""
    with open(path) as f:
        head = f.readline().split()
        if head[:2] != ["lsrec", "1"] or head[2] != "seats" or head[4] != "width":
            raise ValueError("%s: not an lsrec 1 file" % path)
        seats, width = int(head[3]), int(head[5])
        rows, row = [], None
        for line in f:
            w = line.split()
            if not w or w[0].startswith("#"):
                continue
            if w[0] == "end":
                rows += [row] * (int(w[1]) - len(rows))
                break
            frame, b = int(w[0]), bytes.fromhex(w[1])
            if len(b) != seats * width or frame < len(rows) or row is None and frame:
                raise ValueError("%s: bad line %r" % (path, line.strip()))
            rows += [row] * (frame - len(rows))
            rows.append(b)
            row = b
    return seats, width, rows


class LsUpParser:
    """Up packets from the Saturn's byte stream, (run low byte, pad, info, LEAD or None); resyncs on the next sync after
    a bad one (v2: an A6 or A4 seen)."""

    def __init__(self, width=1):
        self.width = width
        self.buf = bytearray()
        self.bad = 0
        self.v2 = False

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = next((k for k, b in enumerate(self.buf) if b in (SYNC, LS_UPSYNC2, LS_UPSYNC3)), -1)
            if i < 0:
                self.buf.clear()
                return out
            del self.buf[:i]
            v3 = self.buf[0] == LS_UPSYNC3
            n = 4 + self.width + v3
            if len(self.buf) < n:
                return out
            if ls_chk(self.buf[1:n - 1]) == self.buf[n - 1]:
                self.v2 = self.v2 or self.buf[0] != SYNC
                k = n - 2 - v3
                out.append((self.buf[1], int.from_bytes(self.buf[2:k], "big"), self.buf[k],
                            self.buf[n - 2] if v3 else None))
                del self.buf[:n]
            else:
                self.bad += 1
                del self.buf[:1]


class LsDownParser:
    """The hook's receiver, byte for byte (patches/bomberman/hook.c): bundles in order, deltas on the last one."""

    def __init__(self, seats, width=1):
        self.seats, self.width = seats, width
        self.next = 0
        self.last = bytes(seats * width)
        self.st, self.need, self.body = 0, 0, bytearray()
        self.bad = 0
        self.v2 = False                 # a span of 0 came: the helper takes A6
        self.rate = None                # the runs of the last LS_RATE (a v3 hook then sends A4)
        self.is_rate = False
        self.masks = 2 if seats > 8 else 1
        self.resets = 0

    def feed(self, data):
        out = []
        for b in data:
            if self.st in (0, 1, 6):
                if self.st and b == self.next & 0xFF:
                    self.body, self.st = bytearray([b]), 2 if self.st == 1 else 7
                else:
                    self.st = 1 if b == SYNC else 6 if b in (LS_SPAN, LS_RATE) else 9 if b == LS_RESET else 0
                    self.is_rate = b == LS_RATE
            elif self.st >= 9:              # the hooks take the byte after any A9 as RESET's 52, sync or not
                self.st = self.st + 1 if b == (0x52, 0x53, 0x9E)[self.st - 9] else 0
                if self.st == 12:
                    self.resets += 1
                    self.st = 0
            elif self.st == 7:
                self.body.append(b)
                self.st = 8
            elif self.st == 8:
                self.st = 0
                if ls_chk(self.body) != b:
                    self.bad += 1
                    continue
                if self.is_rate:
                    self.v2, self.rate = True, self.body[1]
                    continue
                self.v2 = self.v2 or not self.body[1]
                for _ in range(self.body[1]):
                    out.append((self.next, self.last))
                    self.next += 1
            elif self.st in (2, 5):
                lo = self.st == 2
                if b >> (min(self.seats, 8) if lo else self.seats - 8):
                    self.bad += 1
                    self.st = 0
                    continue
                self.body.append(b)
                if lo and self.masks == 2:
                    self.st = 5
                    continue
                mask = int.from_bytes(self.body[1:1 + self.masks], "little")
                self.need, self.st = bin(mask).count("1") * self.width, 3 if mask else 4
            elif self.st == 3:
                self.body.append(b)
                self.need -= 1
                if not self.need:
                    self.st = 4
            else:
                self.st = 0
                if ls_chk(self.body) != b:
                    self.bad += 1
                    continue
                cur, k, w = bytearray(self.last), 1 + self.masks, self.width
                mask = int.from_bytes(self.body[1:1 + self.masks], "little")
                for i in range(self.seats):
                    if mask >> i & 1:
                        cur[i * w:(i + 1) * w] = self.body[k:k + w]
                        k += w
                self.last = bytes(cur)
                out.append((self.next, self.last))
                self.next += 1
        return out


class LsRelay:
    """The host's collector: every session console's pad for a frame in, one bundle per frame out, the same for every
    seat. A source is a console in the session (a seat or a watcher); ports[p] is the source whose pad port p plays
    (None: an idle pad), and may change between any two bundles."""

    def __init__(self, seats, delay, clock=time.monotonic, width=1, sources=None):
        self.seats, self.delay, self.clock, self.width = seats, delay, clock, width
        self.nsrc = max(seats, sources or 0)
        self.ports = list(range(seats))
        self.map_from = 0               # the first frame bundled with the current ports
        self.pads = {}                  # pad frame (run + delay) -> [pad or None per source]
        self.next = 0                   # the next frame to bundle
        self.pnext = 0                  # the next pad frame to bundle: next - shift
        self.shift = 0                  # input delay added since the start: + a bundle repeated, - a pad frame dropped
        self.repeat = 0                 # repeats still to add
        self.lower = 0                  # pad frames still to drop, each equal to the bundle before it
        self.changed = 0                # the last frame the delay changed at
        self.breaks = 0                 # a change waits for this many bundles in a row equal to the last (0: never)
        self.quiet = 0                  # bundles in a row equal to the one before (a sync point counts as a break)
        self.bundles = collections.OrderedDict()
        self.pframes = {}               # frame bundled -> the pad frame it plays (a repeat: the one it repeats)
        self.arrived = {}               # pad frame -> when each source's pad for it came in
        self.leads = {}                 # pad frame bundled -> each source's lead, s, on the last played pad in
        self.dead = set()               # sources given up on (they never hold a frame)
        self.no_show = LS_NO_SHOW_S     # the session game's wait for a source's first run (game_no_show_s)
        self.heard = [clock()] * self.nsrc  # when each source's helper last spoke on the session
        self.alive = [clock()] * self.nsrc  # when each source's console last showed life, as its helper says
        self.spared = set()             # sources with no first run no_show into the session, still showing life
        self.hashes = {}                # frame -> {source: hash}
        self.consoles = set()           # sources a game console plays: they send state hashes
        self.absent = set()             # ports with nobody at the start: their pad is unplugged for the session
        self.desync = 0
        self.first_desync = None
        self.parts = False              # the hooks check in parts (LS_PARTS), as the host's own Saturn says
        self.part_first = {}            # part -> (the frame it first differed at, the last frame it was equal or None)
        self.part_ok = {}               # part -> the last frame every console's check of it was equal
        self.hints = 0                  # LS_HINTS checks that differed
        self.late = 0
        self.last = [0] * self.nsrc     # frames each source's pad was the last one in
        self.hold = None                # bundle nothing from this frame on: every console stops at the same run
        self.first_t = {}               # frame -> when its first pad came in
        self.late_sum, self.late_n, self.last_mark = [0.0] * self.nsrc, [0] * self.nsrc, [0] * self.nsrc
        self.lined_up = False           # every seat has reached its first run: bundle 0 goes out
        self.t_start = clock()
        self.record = None              # an LsRecorder: every bundle goes to it too
        self.replay = None              # [bundle per frame]: sent in place of the pads, paced by the consoles' runs

    def remap(self, ports):
        """Ports play these sources from the next frame bundled on (absent ports stay unplugged). Returns that frame,
        or None when nothing changes."""
        ports = [None if p in self.absent else s for p, s in enumerate(ports[:self.seats])]
        ports += [None] * (self.seats - len(ports))
        if ports == self.ports:
            return None
        self.ports, self.map_from = ports, self.next
        return self.next

    def _played(self):
        return [s for p, s in enumerate(self.ports) if s is not None and p not in self.absent and s not in self.dead]

    def put(self, src, frame, pad):
        if src in self.dead or frame < self.pnext or frame >= self.pnext + LS_KEEP:
            self.late += frame < self.pnext
            return
        row = self.pads.get(frame)
        now = self.clock()
        if row is None:
            row = self.pads[frame] = [None] * self.nsrc
            self.first_t[frame] = now
        if row[src] is None:
            row[src] = ls_pad(pad, self.width)
            self.arrived.setdefault(frame, [None] * self.nsrc)[src] = now
            self.late_sum[src] += now - self.first_t[frame]
            self.late_n[src] += 1
            if frame == self.pnext and not self.missing():
                self.last[src] += 1

    def _watching(self):
        """Consoles in the session that play no port: they must reach a sync point too, or their game splits off."""
        played = set(self.ports)
        return [s for s in sorted(self.consoles) if isinstance(s, int) and s not in played and s not in self.dead]

    def missing(self):
        if self.pnext < self.delay:
            if self.lined_up:
                return []
            # a console that boots faster must not run into the intro movie alone: it would wait for the others
            # there, frozen, and a MiSTer does not come back from that
            row = self.pads.get(self.delay, [None] * self.nsrc)
            gone = [s for s in self._played() if row[s] is None]
            self.lined_up = not gone
            return gone
        row = self.pads.get(self.pnext, [None] * self.nsrc)
        gone = [s for s in self._played() if row[s] is None]
        if not gone and self._syncing(row):
            gone = [s for s in self._watching() if row[s] is None]
        return gone

    def _syncing(self, row):
        return any(row[s] == LS_SYNC[self.width] for s in self._played() if s in self.consoles)

    def add_delay(self, n):
        """Every console plays its pads n frames later from the next frame bundled: that many repeats of the last
        bundle, the same on every seat. n < 0: that many frames sooner, each by leaving out a pad frame equal to the
        bundle before it, so no press or release is lost."""
        if n >= 0:
            k = min(n, self.lower)
            self.lower -= k
            self.repeat += n - k
        else:
            k = min(-n, self.repeat)
            self.repeat -= k
            self.lower += -n - k

    def delay_now(self):
        """The input delay once every change asked for is made."""
        return self.delay + self.shift + self.repeat - self.lower

    def emit(self):
        """Frames newly bundled, in order."""
        out = []
        while self.hold is None or self.next < self.hold:
            at_break = self.quiet >= self.breaks
            if self.replay is not None:
                if self.next >= len(self.replay):
                    self.hold = self.next       # the recording ends: every console stops at the same run
                    break
                if self.missing():
                    break
                self.pads.pop(self.pnext, None)
                self.first_t.pop(self.pnext, None)
                arr = self.arrived.pop(self.pnext, None)
                self.pnext += 1
                self._bundle(self.replay[self.next], self.pnext - 1, arr)
                out.append(self.next - 1)
                continue
            if self.repeat and self.next and self.pnext >= self.delay and at_break:
                if self.record:
                    self.record.add(self.next, self.bundles[self.next - 1])
                self.bundles[self.next] = self.bundles[self.next - 1]
                self.pframes[self.next] = self.pframes.get(self.next - 1)
                self.repeat -= 1
                self.shift += 1
                self.changed = self.next
                self.quiet += 1
                self.next += 1
                out.append(self.next - 1)
                continue
            if self.missing():
                break
            f = self.pnext
            row = self.pads.pop(f, [None] * self.nsrc)
            self.first_t.pop(f, None)
            arr = self.arrived.pop(f, None)
            sync = LS_SYNC[self.width]
            pads = []
            for p, s in enumerate(self.ports):
                if p in self.absent:
                    pads.append(LS_ABSENT[self.width])
                elif f < self.delay or s is None or s in self.dead or row[s] is None:
                    pads.append(0)
                else:
                    pads.append(row[s])
            syncing = f >= self.delay and self._syncing(row)
            if syncing:
                # a console waits at a sync point: every port with no console (empty, or a bench player) is there too
                live = lambda p: self.ports[p] is not None and self.ports[p] in self.consoles and \
                    self.ports[p] not in self.dead and p not in self.absent
                pads = [pads[p] if live(p) else sync for p in range(self.seats)]
                if any(row[s] != sync for s in self._watching()) and all(x == sync for x in pads):
                    pads[0] = 0         # a watching console is not there yet: the wait goes on (a ready pad reads 0)
            b = ls_row(pads, self.width)
            same = b == self.bundles.get(self.next - 1)
            if self.lower and self.next and f >= self.delay and same and at_break:
                self.lower -= 1
                self.shift -= 1
                self.changed = self.next
                self.pnext += 1
                continue
            self.quiet = max(self.quiet + 1, self.breaks) if syncing else self.quiet + 1 if same else 0
            self._bundle(b, f, arr)
            self.pnext += 1
            out.append(self.next - 1)
        return out

    def _bundle(self, b, f, arr):
        """Bundle b as the next frame, playing pad frame f (arr: when each source's pad for f came in, or None)."""
        if self.record:
            self.record.add(self.next, b)
        self.bundles[self.next] = b
        self.pframes[self.next] = f
        last = max([arr[s] for s in self._played() if arr[s] is not None] or [None]) if arr else None
        if last is not None:
            self.leads[f] = [None if t is None else max(0.0, last - t) for t in arr]
        while len(self.bundles) > LS_KEEP:
            self.leads.pop(self.pframes.pop(self.bundles.popitem(last=False)[0], None), None)
        self.next += 1

    def parts_text(self):
        """Each part's first differing check (and the last equal one before it), when the hooks check in parts."""
        if not self.parts:
            return ""
        def one(p):
            if p not in self.part_first:
                return "%s -" % p
            f, ok = self.part_first[p]
            return "%s %d%s" % (p, f, "" if ok is None else " (equal at %d)" % ok)
        return "; checks first differed: %s; %s differed %d times" % (
            ", ".join(one(p) for p in LS_PARTS if p not in LS_HINTS), "/".join(LS_HINTS), self.hints) + \
            "".join(" (first %s)" % one(p) for p in LS_HINTS if p in self.part_first)

    def lead_of(self, frame, src):
        """How long before the last played pad in for the pad frame bundle `frame` plays this source's came in, s
        (None: not known). A console ahead of the session waits that long at the host, and no delay covers it."""
        ld = self.leads.get(self.pframes.get(frame))
        return ld[src] if ld is not None and isinstance(src, int) and src < len(ld) else None

    def heard_from(self, src):
        self.heard[src] = self.clock()

    def seen_alive(self, src, t):
        if 0 <= src < self.nsrc:
            self.alive[src] = max(self.alive[src], t)

    def window(self):
        """Per port since the last call, of the source playing it: (mean ms its pads came after the first pad of the
        same frame, or None; frames the host held for it at the head, its pad the last one in)."""
        out = []
        for s in self.ports:
            if s is None:
                out.append((None, 0))
            else:
                out.append((self.late_sum[s] * 1000.0 / self.late_n[s] if self.late_n[s] else None,
                            self.last[s] - self.last_mark[s]))
        self.late_sum, self.late_n, self.last_mark = [0.0] * self.nsrc, [0] * self.nsrc, list(self.last)
        return out

    def check_lost(self, own):
        """Sources newly given up on: their helper has been silent LS_LOST_S (a loading console's helper is not)."""
        now = self.clock()
        gone = [s for s in range(self.nsrc) if s != own and s not in self.dead and now - self.heard[s] >= LS_LOST_S]
        self.dead.update(gone)
        return gone

    def check_no_show(self, own):
        """Sources newly given up on before bundle 0: no pad for their first run while another seat's is in, and no
        life from their console for self.no_show (a game that never booted). Never once bundle 0 is out, and never
        our own."""
        if self.lined_up:
            return []
        gone = self.missing()
        if len(gone) == len(self._played()):
            return []
        # with no source played, emit() would bundle without end
        now = self.clock()
        late = [s for s in gone if s != own]
        gone = [s for s in late if now - self.alive[s] >= self.no_show]
        self.spared = set(late) - set(gone) if now - self.t_start >= self.no_show else set()
        self.dead.update(gone)
        return gone

    def put_hash(self, src, frame, h):
        if src in self.dead:
            return
        if isinstance(src, int):
            self.consoles.add(src)
        if frame < self.next - LS_KEEP:
            return
        row = self.hashes.setdefault(frame, {})
        row[src] = h
        part = LS_PARTS[frame >> 2 & 3] if self.parts else None
        vals = [v for k, v in row.items() if k != "bad"]
        if len(set(vals)) > 1 and not row.get("bad"):
            row["bad"] = True
            if part is not None and part not in self.part_first:
                self.part_first[part] = (frame, self.part_ok.get(part))
            if part in LS_HINTS:
                self.hints += 1
            else:
                self.desync += 1
                if self.first_desync is None:
                    self.first_desync = (frame, dict((k, v) for k, v in row.items() if k != "bad"))
        elif part is not None and part not in self.part_first and len(vals) >= max(2, len(self.consoles)):
            self.part_ok[part] = max(frame, self.part_ok.get(part, -1))
        for f in [f for f in self.hashes if f < self.next - LS_KEEP]:
            del self.hashes[f]


class LsFeed:
    """Our Saturn's side of a session: its up packets in, the bundles out at its own pace."""

    def __init__(self, seat, seats, delay, clock=time.monotonic, width=1):
        self.seat, self.seats, self.delay, self.clock, self.width = seat, seats, delay, clock, width
        self.parser = LsUpParser(width)
        # every packet must earn room for the largest bundle, or a bundle where every pad changed is never sent
        self.burst = max(LS_BURST, 4 + (seats > 8) + seats * width)
        self.burst_max = max(LS_BURST_MAX, self.burst)
        self.tail = b""                # the rest of a packet the FIFO window cut (A6, A4): sent before anything else
        self.win = collections.deque()  # (time, bytes) sent to an A6/A4 hook within the last LS_FIFO_WIN_S
        self.win_bytes = 0
        self.stalled = False            # its last packet said it waits for a bundle
        self.step_t = None              # when its last packet for a current run came (a step or a wait: a FIFO read)
        self.since_step = 0             # ... and the bytes sent it since
        self.loading = False            # it went quiet past a run's gap after that packet (LS_LOAD_S)
        self.run = -1                   # the latest run of the game's input step we have its pad for
        self.pad = 0
        self.bundles = {}
        self.have = 0                   # bundles held for every frame below this
        self.sent = 0                   # the next bundle to send the Saturn
        self.credit = 0
        self.sent_at = {}
        self.pframe = {}                # bundle frame -> the pad frame it plays, as the host said (the delay moves)
        self.lead = {}                  # bundle frame -> how long our pad for it waited at the host for the last one
        self.pad_t = {}                 # pad frame -> when our Saturn's pad for it reached us
        self.lead_sum = self.lead_n = self.unsent = 0    # bundles already sent past each run when it began
        self.up_bytes = self.down_bytes = self.packets = self.naks = self.gaps = self.resent = 0
        self.aux_raw = {}
        self.aux = dict((k, 0) for k in LS_AUX[1:])
        self.hashes = []                # (frame, hash) not yet passed on
        self.parts = False              # its hook's checks come in parts (LS_CAP_PARTS in a wait's packet)
        self.read2 = False              # its hook reads its FIFO twice a field (LS_CAP_READ2): LS_FIFO_WIN2_S
        self.probe = False              # its hook is a lag probe build (LS_CAP_PROBE)
        self.probe_runs = collections.deque(maxlen=64)  # the runs its watched value changed at, not yet taken
        self.probe_last = None
        self.digest = hashlib.sha1()
        self.digests = []               # (frames, hex) at each LS_DIGEST_EVERY
        self.hash_log = None            # a bench's file: "run hash" for each state hash our console sent
        self.last_rx = clock()
        self.keepalive = False          # its hook sends an old run when it has sent nothing for a few fields
        self.max_quiet = 0.0            # the longest silence from our Saturn since its first keepalive
        self.p1_start = None            # the first frame P1's pad holds START
        self.v2, self.queue, self.queue_v2 = False, LS_QUEUE, LS_QUEUE2
        self.probe_t = None
        self.waiting = None             # the run our Saturn said it waits for
        self.rtt = None                 # smoothed: a bundle sent to the end of our Saturn's wait for it (the modem)
        self.rtt_t = 0.0                # when the last wait was measured
        self.spike = None               # (first, last) wait of the current spell of spike round trips
        self.loops = collections.deque(maxlen=LS_LOOP_RUNS)   # each bundle: our pad in to it back, less our lead
        self.loop = None                # at the last wait: LS_LOOP_Q of those plus the modem's round trip
        self.rtt_samples = collections.deque(maxlen=256)    # (when, s) each wait's round trip, for --sync edge
        self.lead_samples = collections.deque(maxlen=256)   # (when, s) each step's LEAD bound on it (A4), for edge
        self.fifo_samples = collections.deque(maxlen=256)   # (when, s) a bundle's wait for the FIFO window, for edge
        self.ready_t = {}               # frame -> when it could go (inside the queue, not loading): its FIFO wait
        self.resent_fr = set()          # frames sent again by a go-back: their sent_at is the later copy's
        self.gap_t = None               # the first packet after a silence: bundles sent before it may have sat out
        self.need = 0                   # frames of input delay its loop asks for (0: it has not waited)
        self.waits = 0                  # waits measured: the host takes `need` afresh when this changes
        self.wait_run = 0               # the run of the last one
        self.v3 = False                 # its hook took a LS_RATE: its packets carry LEAD
        self.every = False              # its hook says it sends every run
        self.can_reset = False          # its hook takes LS_RESET
        self.leaving = False            # its player pressed A+B+C+Start: its pad is idle from that run on
        self.leave_t = None             # when it was pressed
        self.leave_down = False         # LEAD's leave bit in its latest packet for a current run
        self.fast = False               # its round trip was short once: every run from then on, unless ...
        self.slow_line = False          # ... sending every run filled its line: rare until it is fast again
        self.slow_n = self.fast_n = 0   # round trips in a row past LS_SLOW_RTT / under LS_FAST_RTT
        self.load_t = None              # when our Saturn last showed it was loading: a go-back or an old-run keepalive
        self.rate_t, self.rate_tries = None, 0
        self.held = collections.deque()     # (run, fewest bundles its hook held at a step up to that run)
        self.held_from = None           # the first run LEAD covers
        self.fps_mark = (clock(), 0)
        self.fps = 0.0
        self.nak_bad = 0                # its rx error count at the last go-back

    def _unwrap(self, fr8):
        base = self.run + 1
        r = (base & ~0xFF) | fr8
        if r < base - 128:
            r += 256
        elif r > base + 127:
            r -= 256
        return r

    def feed(self, data):
        """[(frame, pad)]: the pads this data made known, each for the frame it is played in."""
        self.up_bytes += len(data)
        now = self.clock()
        if self.keepalive:
            self.max_quiet = max(self.max_quiet, now - self.last_rx)
        self.last_rx = now
        out = []
        for fr8, pad, info, lead in self.parser.feed(data):
            self.packets += 1
            self.stalled = bool(info & LS_STALL)
            if info & LS_CAP_PARTS and not info & LS_VALID:
                self.parts = True
            if info & LS_CAP_READ2 and not info & LS_VALID and not self.read2:
                self.read2 = True
                log.info("lockstep: our Saturn's hook reads its FIFO twice a field: the window is %.1f ms",
                         self.win_s() * 1000)
            if info & LS_CAP_PROBE and not info & LS_VALID:
                self.probe = True
            if self.parser.v2 and not self.v2:
                self.v2, self.queue = True, self.queue_v2
            if not self.v2:
                self.credit = min(self.credit + self.burst, self.burst_max)
            r = fr8 if self.run < 0 else self._unwrap(fr8)
            if r > self.run >= 0 and self.v3 and lead is not None and not info & LS_STALL:
                self._lead_sample(r, lead, now)
            if r >= self.run:
                self.step_t, self.since_step, self.loading = now, 0, False
            if lead is not None:
                self._lead(max(r, self.run), lead, now, r >= self.run)
            if self.leaving:
                pad = 0
            if r < self.run:
                self.keepalive = True
                self.load_t = now               # an old run: the hook keeps the line alive through a load
            if info & LS_STALL and r >= self.run and self.waiting is None:
                self.waiting = r
            if r <= self.run:
                if r == self.run and info & LS_VALID and self.probe and r % 8 == 6:
                    self._probe_age(r, info & 0x3F)     # a probe hook's step after a wait in its pad read
                if r == self.waiting and not info & LS_STALL:     # an A6 hook says its wait ended
                    self._waited(now)
                # a modem line holds bundles longer than LS_NAK_S: go back on a lost one, not a late one
                if (info & LS_STALL and r == self.run and self.sent > r and
                        (now - self.sent_at.get(r, 0.0) >= self.nak_after() or self.aux["rx_bad"] > self.nak_bad)):
                    self.naks += 1
                    self.resent += self.sent - r
                    self.sent = r
                    self.load_t = now           # a go-back: the bundles in flight measure nothing
                    self.nak_bad = self.aux["rx_bad"]
                continue
            if self.waiting is not None and r > self.waiting:
                self._waited(now)
            if self.run >= 0 and r > self.run + 1:
                self.gaps += r - self.run - 1
                out += [(q + self.delay, self.pad) for q in range(self.run + 1, r)]
                for q in range(self.run + 1, r):
                    self._pad_in(q + self.delay, now)
            self.run, self.pad = r, pad
            if now - self.fps_mark[0] >= 1.0:
                self.fps = (r - self.fps_mark[1]) / (now - self.fps_mark[0])
                self.fps_mark = (now, r)
            out.append((r + self.delay, pad))
            self._pad_in(r + self.delay, now)
            self.lead_sum += max(0, self.sent - r)
            self.lead_n += 1
            self.unsent += self.sent <= r
            if info & LS_VALID:
                kind, v = r % 4, info & 0x3F
                if kind == 0:
                    self.hashes.append((r, v))
                    if self.hash_log:
                        self.hash_log.write("%d %02x\n" % (r, v))
                elif self.probe and r % 8 == 6:
                    self._probe_age(r, v)
                else:
                    k = LS_AUX[kind]
                    if k in self.aux_raw:
                        self.aux[k] += (v - self.aux_raw[k]) & 0x3F
                    self.aux_raw[k] = v
        return out

    def _lead_sample(self, r, lead, now):
        """A4: the hook held bundle r + lo - 1 at run r's step and sent this packet right after, so its arrival less
        that bundle's send bounds the modem round trip from above (lo: LEAD, the fewest held since its last packet)."""
        gap = now - self.step_t if self.step_t is not None else 0.0
        if gap > 2.0 * (1 if self.every else LS_UPK) / max(self.fps, LS_LOAD_FPS):
            self.gap_t = now
        lo = lead & LS_LEAD_NONE
        f = r + lo - 1
        sent = self.sent_at.get(f)
        if not 1 <= lo < LS_LEAD_NONE or sent is None or self.loading or f in self.resent_fr or \
                (self.load_t is not None and sent <= self.load_t) or (self.gap_t is not None and sent <= self.gap_t):
            return
        if now > sent:
            self.lead_samples.append((now, now - sent))

    def _probe_age(self, r, v):
        """v: runs since the probe's value changed, at run r (63: too old to place)."""
        if v < 63 and r - v != self.probe_last:
            self.probe_last = r - v
            self.probe_runs.append(r - v)

    def _pad_in(self, pf, now):
        self.pad_t.setdefault(pf, now)
        self.pad_t.pop(pf - LS_KEEP, None)

    def add(self, frame, row, pframe=None, lead=None):
        """Bundle `frame`, which plays pad frame `pframe`; our pad for it waited `lead` s at the host for the last one
        in (None: not known; its first copy says)."""
        if frame >= self.have:
            self.bundles[frame] = bytes(row)
            if self.sent <= frame < self.run + self.queue and self.run >= 0 and not self.loading:
                self.ready_t.setdefault(frame, self.clock())
            if pframe is not None and lead is not None and frame not in self.pframe:
                self.pframe[frame], self.lead[frame] = pframe, lead
                pad = self.pad_t.get(pframe)
                if pad is not None and (self.load_t is None or pad > self.load_t):
                    self.loops.append(max(0.0, self.clock() - pad - lead))
        while self.have in self.bundles:
            b = self.bundles[self.have]
            if self.p1_start is None and self.have >= self.delay and b and self.width != LS_TRANSPORT and \
                    int.from_bytes(b[:self.width], "big") not in (LS_SYNC[self.width], LS_ABSENT[self.width]) and \
                    b[0] & LS_START_BIT:
                self.p1_start = self.have
            self.digest.update(b)
            self.have += 1
            if self.have % LS_DIGEST_EVERY == 0:
                self.digests.append((self.have, self.digest.hexdigest()[:16]))
        for f in [f for f in self.bundles if f < self.sent - LS_KEEP]:
            del self.bundles[f]
            self.ready_t.pop(f, None)
            self.pframe.pop(f, None)
            self.lead.pop(f, None)

    def _lead(self, run, lead, now, current):
        if not self.v3:
            log.info("lockstep: our Saturn's hook takes LS_RATE (A4)")
        self.v3, self.every = True, bool(lead & LS_LEAD_EVERY)
        self.can_reset = bool(lead & LS_LEAD_RESET)
        if lead & LS_LEAD_LEAVE and not self.leaving:
            self.leaving, self.leave_t = True, now
            log.info("lockstep: our player pressed A+B+C+Start at run %d: leaving the game", run)
        if current:                     # a keepalive's old run carries pad 0, not a release
            self.leave_down = bool(lead & LS_LEAD_LEAVE)
        if lead & LS_LEAD_NONE == LS_LEAD_NONE:
            return
        if self.held_from is None:
            self.held_from = run
        self.held.append((run, lead & LS_LEAD_NONE))
        while self.held and self.held[0][0] < run - LS_LOWER_RUNS:
            self.held.popleft()

    def leave_held(self, now):
        """Its player still holds A+B+C+Start, at most LS_LEAVE_HOLD_S from the press."""
        return self.leave_down and self.leave_t is not None and now - self.leave_t < LS_LEAVE_HOLD_S

    def spare(self):
        """(fewest bundles its hook held at a step, the first run that covers) over the last LS_LOWER_RUNS runs, or
        None before it has that many."""
        if not self.held or self.held[-1][0] - self.held_from < LS_LOWER_RUNS:
            return None
        return min(h for _, h in self.held), max(self.held_from, self.held[-1][0] - LS_LOWER_RUNS)

    def link(self):
        """What the host adapts the delay to: its hook's queue, its ask, waits measured and the last one's run, and
        LEAD (fewest bundles held over the last LS_LOWER_RUNS runs, and the first run that covers; held None: unknown)."""
        sp = self.spare()
        return dict(queue=self.queue, need=self.need, waits=self.waits, wait_run=self.wait_run,
                    held=None if sp is None else min(sp[0], 254), held_from=0 if sp is None else sp[1])

    def hook_text(self):
        if not self.v2:
            return "A5"
        if not self.v3:
            return "A6 (queue %d)" % self.queue
        h = sorted(x for _, x in self.held)
        return "A4 (queue %d, %s%s, bundles held over the last %d runs: fewest %s, median %s, most %s)" % (
            self.queue, "every run" if self.every else "every %d runs" % LS_UPK,
            ", checks in parts" if self.parts else "", LS_LOWER_RUNS,
            *(("-",) * 3 if not h else (h[0], h[len(h) // 2], h[-1])))

    def want_every(self):
        return self.fast and not self.slow_line

    def _waited(self, now):
        """Our Saturn's wait for a bundle ended (an A5 hook says so only with its next run, so the game's own time is in
        it): the modem's round trip, from when we sent the bundle, which paces the line. The ask is the loop the input
        delay must cover: our pad in to the bundle that plays it back from the host (less our lead on the last pad in
        there), LS_LOOP_Q of the last LS_LOOP_RUNS bundles' (`add`), plus that round trip. A wait that spans a load
        measures nothing, and a pad in before a load is no loop."""
        sent = self.sent_at.get(self.waiting)
        if sent is not None and self.load_t is not None and sent <= self.load_t:
            log.info("lockstep: a wait on run %d spans a load (%.0f ms): not a round trip", self.waiting,
                     (now - sent) * 1000)
            self.waiting = None
            return
        if self.waiting in self.sent_at:
            x = now - self.sent_at[self.waiting]
            self.rtt_samples.append((now, x))
            # a spike (a few hundred ms) is not the line: its waits come one after another, and once the delay covers
            # the line they are its only waits, so smoothed in (or quantiled: they are most of the samples) they take
            # the round trip, the ask and the floor under any lowering to the spike for good (#34). Its waits still
            # count (they put a lowering back); only waits that slow for LS_SPIKE_S move the round trip
            spike = False
            if self.rtt is not None and x > LS_SPIKE_X * self.rtt:
                first = now if self.spike is None or now - self.spike[1] > LS_SPIKE_S else self.spike[0]
                self.spike, spike = (first, now), now - first < LS_SPIKE_S
            else:
                self.spike = None
            if spike:
                pass
            elif self.rtt is not None and now - self.rtt_t >= LS_RTT_STALE_S:
                self.rtt = 0.8 * min(self.rtt, x) + 0.2 * x     # from a slower spell long gone, or this wait is the
            else:                                               # odd one
                self.rtt = x if self.rtt is None else 0.8 * self.rtt + 0.2 * x
            self.rtt_t = now
            self.fast = self.fast or self.rtt <= LS_FAST_RTT
            if self.loops:
                # every bundle's time back, not this wait's: a wait happens only on a bundle later than the delay
                # covers, so a loop timed on waits alone is the delay or more and the ask would climb to the cap
                q = sorted(self.loops)
                self.loop = q[min(len(q) - 1, int(LS_LOOP_Q * len(q)))] + self.rtt
            rare = self.v2 and not self.every
            # a rare hook's pad reaches us up to LS_UPK - 1 runs after its run: the loop misses that much
            ask = max(self.loop or 0.0, self.rtt)
            self.need = int(math.ceil(ask * max(self.fps, 1.0))) + LS_DELAY_MARGIN + (LS_UPK - 1) * rare
            self.waits += 1
            self.wait_run = self.waiting
            self.slow_n = self.slow_n + 1 if x > LS_SLOW_RTT else 0
            self.fast_n = self.fast_n + 1 if x <= LS_FAST_RTT else 0
            if self.every and not self.slow_line and self.slow_n >= LS_SLOW_SAMPLES:
                self.slow_line = True
                log.info("lockstep: round trip %.0f ms sending every run (%d in a row): back to every %d runs",
                         self.rtt * 1000, self.slow_n, LS_UPK)
            elif self.slow_line and self.fast_n >= LS_FAST_SAMPLES:
                self.slow_line = False
                log.info("lockstep: round trip %.0f ms, %d in a row under %.0f ms: every run again", self.rtt * 1000,
                         self.fast_n, LS_FAST_RTT * 1000)
        self.waiting = None

    def nak_after(self):
        return max(LS_NAK_S, LS_NAK_RTTS * self.rtt) if self.rtt else LS_NAK_S

    def room(self, now):
        """Bytes the Saturn can take now: an A5 hook's credit, or what the FIFO window has left (A6, A4), and while it
        loads no more than its FIFO after its last packet."""
        if not self.v2:
            return self.credit
        while self.win and self.win[0][0] <= now - self.win_s():
            self.win_bytes -= self.win.popleft()[1]
        if self.v3 and not self.loading and not self.stalled and self.step_t is not None and \
                now - self.step_t >= (1 if self.every else LS_UPK) / max(self.fps, LS_LOAD_FPS) + LS_LOAD_S:
            self.loading = True                     # from its last packet on: a wait that spans it is no round trip
            self.load_t = max(self.load_t or 0.0, self.step_t)
        if self.loading:
            return min(LS_FIFO - self.win_bytes, LS_FIFO - self.since_step)
        return LS_FIFO - self.win_bytes

    def _spend(self, now, n):
        if self.v2:
            self.win.append((now, n))
            self.win_bytes += n
            self.since_step += n
        else:
            self.credit -= n

    def wake_in(self, now):
        """Seconds until the FIFO window has room again (A6, A4 with bundles waiting)."""
        return max(0.001, self.win[0][0] + self.win_s() - now) if self.win else LS_FIELD_S

    def win_s(self):
        """No more than LS_FIFO bytes in any window this long: LS_FIFO_WIN2_S for a hook that reads twice a field."""
        return LS_FIFO_WIN2_S if self.read2 else LS_FIFO_WIN_S

    def out(self):
        """Bytes for the Saturn now: never more than its queue - 1 past its run, within a budget earned per packet it
        sent (A5) or the FIFO window (A6, which sends rarely and takes a span for bundles that repeat the last one)."""
        data = b""
        idle = bytes(self.seats * self.width)
        now = self.clock()
        # a transport game's seat never gets its own slot back (its hook keeps its own): a 2-seat bundle is one FIFO window
        own = self.seat * self.width if self.width == LS_TRANSPORT and self.seat < self.seats else None
        row = (lambda b: b[:own] + idle[:self.width] + b[own + self.width:]) if own is not None else (lambda b: b)
        if self.run < 0:
            return data
        if self.tail:
            n = max(0, min(len(self.tail), self.room(now)))
            data, self.tail = self.tail[:n], self.tail[n:]
            self._spend(now, n)
            if self.tail:
                self.down_bytes += n
                return data
        if not self.v2 and (self.probe_t is None or now - self.probe_t >= LS_PROBE_S):
            self.probe_t = now
            data += ls_pad_reset(ls_span(self.sent, 0))
        want = self.want_every()
        every = LS_RATE_S if self.v3 or self.rate_tries < LS_RATE_TRIES else LS_RATE_SLOW_S
        if self.v2 and (self.v3 and self.every != want or not self.v3) and \
                (self.rate_t is None or now - self.rate_t >= every) and self.room(now) >= 5:
            self.rate_t = now
            self.rate_tries += not self.v3
            pkt = ls_pad_reset(ls_rate(self.sent, 1 if want else LS_UPK))
            self._spend(now, len(pkt))
            data += pkt
        end = self.run + self.queue          # first frame past the window
        while self.sent < self.have and self.sent < end:
            prev = row(self.bundles.get(self.sent - 1, idle)) if self.sent else idle
            n = 1
            if self.v2 and row(self.bundles[self.sent]) == prev:
                while (n < 255 and self.sent + n < min(self.have, end) and
                       row(self.bundles[self.sent + n]) == prev):
                    n += 1
                pkt = ls_span(self.sent, n)
            else:
                pkt = ls_down(self.sent, prev, row(self.bundles[self.sent]), self.width)
            pkt = ls_pad_reset(pkt)
            room = self.room(now)
            # a packet is cut at the window, its rest first in the next, so the window stays full (#38); a transport
            # game's bundle, one window by design, is cut only if it is larger
            if len(pkt) > room and not (self.v2 and room > 0 and (len(pkt) > LS_FIFO or self.width != LS_TRANSPORT)):
                break
            if len(pkt) > room:
                pkt, self.tail = pkt[:room], pkt[room:]
            data += pkt
            self._spend(now, len(pkt))
            for fr in range(self.sent, self.sent + n):
                if fr in self.sent_at:
                    self.resent_fr.add(fr)
                ready = self.ready_t.pop(fr, None)
                if ready is not None and fr not in self.resent_fr and not self.loading and \
                        (self.load_t is None or ready > self.load_t):
                    self.fifo_samples.append((now, now - ready))
                self.sent_at[fr] = now
                self.sent_at.pop(fr - self.queue, None)
                self.resent_fr.discard(fr - self.queue)
            self.sent += n
            if self.tail:
                break
        self.down_bytes += len(data)
        return data


class EdgeDelay:
    """--sync edge's path budget for one seat (#20 B1 point 1; aether-sim edge_model path_budget). The EDGE_Q quantile
    of the seat's whole path over the last EDGE_WINDOW_S: up packet + modem round trip + half the helper-to-helper
    round trip + FIFO wait + the read's phase, the legs summed as histograms (the tail of the sum, not the sum of the
    tails). Pure: no clock or socket of its own."""

    def __init__(self, reads=1, width=1, q=EDGE_Q, field_s=EDGE_FIELD_S):
        self.reads, self.q, self.field_s = reads, q, field_s
        self.up_s = (6 if width == 1 else 7) / 1440.0       # an A4 packet on a 14400 line (8N1: 1,440 bytes a second)
        self.legs = {"modem": collections.deque(), "lead": collections.deque(), "internet": collections.deque(),
                     "fifo": collections.deque()}

    def _add(self, leg, t, x):
        d = self.legs[leg]
        d.append((t, x))
        while d and d[0][0] < t - 2 * EDGE_WINDOW_S:
            d.popleft()

    def modem(self, t, rtt):
        self._add("modem", t, rtt)

    def lead(self, t, rtt):
        """A step's LEAD bound on the modem round trip: the read's phase is already in it."""
        self._add("lead", t, rtt)

    def internet(self, t, rtt):
        self._add("internet", t, rtt)

    def fifo(self, t, wait):
        self._add("fifo", t, wait)

    def _hist(self, leg, t0, t1, scale=1.0):
        h = collections.Counter(int(round(x * scale / EDGE_BIN_S)) for t, x in self.legs[leg] if t0 <= t <= t1)
        n = float(sum(h.values()))
        return {k: v / n for k, v in h.items()} if n else {0: 1.0}

    @staticmethod
    def _conv(a, b):
        out = collections.defaultdict(float)
        for i, p in a.items():
            for j, r in b.items():
                out[i + j] += p * r
        return out

    def count(self, now, leg):
        t0 = now - EDGE_WINDOW_S
        return sum(1 for t, _ in self.legs[leg] if t0 <= t <= now)

    def budget(self, now, delay=None):
        """This seat's path budget (s) over [now - EDGE_WINDOW_S, now]; None (unknown) with fewer than
        EDGE_MIN_SAMPLES modem round trips in it. delay: the seat's now, which it asks no less than with fewer than
        EDGE_LOWER_SAMPLES."""
        t0 = now - EDGE_WINDOW_S
        nw, nl = self.count(now, "modem"), self.count(now, "lead")
        if nw + nl < EDGE_MIN_SAMPLES:
            return None
        n = max(1, int(round(self.field_s / self.reads / EDGE_BIN_S)))
        h = collections.defaultdict(float)
        if nw:
            for k, p in self._conv(self._hist("modem", t0, now), {k: 1.0 / n for k in range(n)}).items():
                h[k] += p * nw / (nw + nl)
        if nl:
            for k, p in self._hist("lead", t0, now).items():
                h[k] += p * nl / (nw + nl)
        h = self._conv(h, self._hist("internet", t0, now, 0.5))
        h = self._conv(h, self._hist("fifo", t0, now))
        b = self._quantile(h)
        if delay is not None and delay != EDGE_DROP and nw + nl < EDGE_LOWER_SAMPLES:
            b = max(b, (delay - 0.5) * self.field_s - EDGE_BIN_S)
        return b

    def _quantile(self, h):
        acc = 0.0
        for k in sorted(h):
            acc += h[k]
            if acc >= self.q - 1e-12:
                return k * EDGE_BIN_S + self.up_s
        return max(h) * EDGE_BIN_S + self.up_s

    @staticmethod
    def fields(budget, field_s=EDGE_FIELD_S):
        """The delay a budget asks for: the path plus half a field, in whole fields (LS_DELAY_MIN to EDGE_DELAY_MAX)."""
        return min(EDGE_DELAY_MAX, max(LS_DELAY_MIN, int(math.ceil((budget + 0.5 * field_s) / field_s - 1e-9))))

    @staticmethod
    def next_delay(d, want, run, last_raise):
        if want > d:
            return want
        if want < d and run - last_raise >= EDGE_LOWER_QUIET:
            return d - 1
        return d


class EdgeSeats:
    """The lockstep host's per-seat delays under --sync edge (R11 13:32Z, 15:32Z): every EDGE_WINDOW_S each seat's
    delay goes to what its own budget asks, capped at the median seat's ask + EDGE_SEAT_CAP; a raise at once, a lowering
    one field at a time and only EDGE_LOWER_QUIET runs after that seat's last raise. Pure."""

    def __init__(self, seats, now=0.0, cap=EDGE_SEAT_CAP, field_s=EDGE_FIELD_S):
        self.cap, self.field_s = cap, field_s
        self.next_t = now + EDGE_WINDOW_S
        self.last_raise = [-EDGE_LOWER_QUIET] * seats

    def evaluate(self, now, run, budgets, delays):
        """[(seat, new delay)] once every EDGE_WINDOW_S. budgets: each seat's (s; None unknown: kept), delays: each
        seat's now (None or EDGE_DROP: not a playing seat)."""
        if now < self.next_t:
            return []
        self.next_t = now + EDGE_WINDOW_S
        want = [None if b is None else EdgeDelay.fields(b, self.field_s) for b in budgets]
        known = sorted(w for s, w in enumerate(want) if w is not None and delays[s] not in (None, EDGE_DROP))
        if not known:
            return []
        top = known[len(known) // 2] + self.cap
        out = []
        for s, w in enumerate(want):
            if w is None or delays[s] in (None, EDGE_DROP):
                continue
            to = EdgeDelay.next_delay(delays[s], min(w, top), run, self.last_raise[s])
            if to > delays[s]:
                self.last_raise[s] = run
            if to != delays[s]:
                out.append((s, to))
        return out


def _edge_pads(pads, width):
    return b"".join((p & ((1 << 8 * width) - 1)).to_bytes(width, "big") for p in pads)


def edge_pack(m, width):
    """D_LS_EDGE's body (#20 B1 point 2): the sender's seat, its decided pads from frame `first`, what it holds of every
    seat (-1 none), the lockstep host's horizon, the sender's path budget (ms), its schedule count and entries
    (frame, seat, delay) from index `s0`, and relayed pads of dropped seats (seat, first, pads)."""
    pads = m["pads"][:255]
    out = struct.pack(">BIB", m["seat"], m["first"], len(pads)) + _edge_pads(pads, width)
    out += b"".join(struct.pack(">i", h) for h in m["have"])
    b = m["budget"]
    out += struct.pack(">IHHHB", m["horizon"], EDGE_NO_BUDGET if b is None else min(EDGE_NO_BUDGET - 1, int(b)),
                       m["nsched"], m["s0"], len(m["sched"]))
    out += b"".join(struct.pack(">IBB", f, s, d) for f, s, d in m["sched"])
    out += struct.pack(">B", len(m["relay"]))
    for s, first, rp in m["relay"]:
        out += struct.pack(">BIB", s, first, len(rp)) + _edge_pads(rp, width)
    return out


def edge_unpack(data, seats, width):
    def pads_at(o, n):
        return [int.from_bytes(data[o + i * width:o + (i + 1) * width], "big") for i in range(n)]
    seat, first, n = struct.unpack_from(">BIB", data, 0)
    o = 6
    pads = pads_at(o, n)
    o += n * width
    have = list(struct.unpack_from(">%di" % seats, data, o))
    o += 4 * seats
    horizon, budget, nsched, s0, k = struct.unpack_from(">IHHHB", data, o)
    o += 11
    sched = [tuple(struct.unpack_from(">IBB", data, o + 6 * i)) for i in range(k)]
    o += 6 * k
    relay, r = [], data[o]
    o += 1
    for _ in range(r):
        s, rf, rn = struct.unpack_from(">BIB", data, o)
        relay.append((s, rf, pads_at(o + 6, rn)))
        o += 6 + rn * width
    if o > len(data):
        raise ValueError("D_LS_EDGE: short")
    return dict(seat=seat, first=first, pads=pads, have=have, horizon=horizon,
                budget=None if budget == EDGE_NO_BUDGET else budget, nsched=nsched, s0=s0, sched=sched, relay=relay)


class EdgeSession:
    """--sync edge's per-helper core (#20 B1 points 2-4), no socket or clock of its own. Each helper decides its own
    seat's pad for frame f from its console's run sample(f) and sends it to every other helper (D_LS_EDGE); a frame is
    released once every seat's pad for it is in and it is under the lockstep host's horizon (its run + EDGE_AHEAD).
    The host alone adds schedule entries (frame, seat, delay): a change lands at or past its horizon; EDGE_DROP plays
    the seat as an idle pad from the frame; a later delay entry for it is its join."""

    def __init__(self, seat, seats, delay, host=False, host_seat=0, width=1, now=0.0):
        self.seat, self.seats, self.is_host, self.host_seat, self.width = seat, seats, host, host_seat, width
        self.sched = [(0, s, delay) for s in range(seats)]
        self._tl, self._tl_n = None, -1
        self.pads = [{} for _ in range(seats)]      # seat -> frame -> decided pad
        self.have = [-1] * seats                    # the highest frame held of each seat with every one before it
        self.peer_have = {}                         # helper seat -> its have list
        self.peer_nsched = {}                       # helper seat -> schedule entries it holds
        self.heard = {}                             # helper seat -> when its last D_LS_EDGE came
        self.budgets = {}                           # player seat -> its last budget (s)
        self.budget = None                          # ours (s), sent to the host
        self.t0 = now
        self.mine = {}                              # our console's pad per run
        self.own_next = 0                           # the next run our console sends
        self.last_own = 0
        self.decided = -1                           # our seat's last decided frame
        self.horizon = EDGE_AHEAD if host else 0
        self.cap = None                             # the lockstep host's stop frame: the horizon goes no further
        self.next_rel = 0
        self.sent_upto, self.sent_t, self.sent_sched = -1, -1e9, 0
        self.rx_size = {}                           # helper seat -> its last D_LS_EDGE's size (diagnostics)

    # -- the delay schedule
    def _timeline(self, s):
        """Seat s's [(frame, delay)] in frame order: a drop cuts every entry at or past its frame."""
        if self._tl_n != len(self.sched):
            tl = [[] for _ in range(self.seats)]
            for g, x, d in self.sched:
                if x >= self.seats:
                    continue
                if d == EDGE_DROP:
                    while tl[x] and tl[x][-1][0] >= g:
                        tl[x].pop()
                tl[x].append((g, d))
            self._tl, self._tl_n = tl, len(self.sched)
        return self._tl[s]

    def _at(self, f, s):
        tl = self._timeline(s)
        i = len(tl) - 1
        while i > 0 and tl[i][0] > f:
            i -= 1
        return tl, i

    def delay_at(self, f, s=None):
        """Seat s's delay at frame f (EDGE_DROP: it plays as an idle pad)."""
        tl, i = self._at(f, self.seat if s is None else s)
        return tl[i][1]

    def dropped(self, f, s):
        return self.delay_at(f, s) == EDGE_DROP

    def sample(self, f, s=None):
        """The run whose pad seat s plays at frame f: f - delay, never back within its timeline since its last join (a
        raise repeats the run before it, a lowering skips); None while it is dropped."""
        tl, i = self._at(f, self.seat if s is None else s)
        if tl[i][1] == EDGE_DROP:
            return None
        best = f - tl[i][1]
        while i > 0 and tl[i - 1][1] != EDGE_DROP:
            best = max(best, tl[i][0] - 1 - tl[i - 1][1])
            i -= 1
        return best

    def schedule(self, frame, seat, delay):
        """The lockstep host: seat's delay from frame on (moved to its horizon if under it). The frame it lands at."""
        delay = min(EDGE_DELAY_MAX, max(LS_DELAY_MIN, delay))
        frame = max(frame, self.horizon, self._timeline(seat)[-1][0] + 1)
        self.sched.append((frame, seat, delay))
        return frame

    def drop(self, seat):
        """The lockstep host: seat plays as an idle pad from the first frame no helper we hear from holds of it."""
        x = max([self.have[seat]] + [h[seat] for h in self.peer_have.values()]) + 1
        self.sched.append((x, seat, EDGE_DROP))
        self._fill()
        return x

    def join(self, seat, delay, now):
        """The lockstep host: a dropped seat's helper is back (heard now); it decides its pads from our horizon."""
        self.heard[seat] = now
        return self.schedule(self.horizon, seat, delay)

    def gone(self, s):
        return s < self.seats and self.dropped(max(self.horizon, self.next_rel), s)

    # -- our console
    def own(self, run, pad):
        if self.seat >= self.seats:     # a watcher: its pad is never played
            return
        self.mine[run] = pad
        self.own_next = max(self.own_next, run + 1)
        if self.is_host:
            self.horizon = max(self.horizon, self.own_next + EDGE_AHEAD)
            if self.cap is not None:
                self.horizon = min(self.horizon, self.cap)
            self._fill()
        self._decide()

    def hold(self, frame):
        """The lockstep host stops every console at frame: no helper releases a frame at or past it."""
        self.cap = frame if self.cap is None else min(self.cap, frame)
        self.horizon = min(self.horizon, self.cap)

    def _decide(self):
        """Our seat's pad for every frame under the horizon whose sample our console has sent."""
        while self.seat < self.seats and self.decided + 1 < self.horizon:
            f = self.decided + 1
            r = self.sample(f)
            if r is None:               # dropped: every helper plays it idle
                self.decided = f
                continue
            if r >= self.own_next:
                break
            if r >= 0:
                self.last_own = self.mine.get(r, self.last_own)     # a run its console skipped: the pad before
                for k in [k for k in self.mine if k < r]:
                    del self.mine[k]
            self._put(self.seat, f, self.last_own if r >= 0 else 0)
            self.decided = f
        self._fill()

    def _put(self, s, f, pad):
        if f > self.have[s]:
            self.pads[s].setdefault(f, pad)

    def _fill(self):
        """Advance what we hold of each seat: its pads, and a dropped seat's frames under the horizon."""
        lim = max(self.horizon, self.next_rel)
        for s in range(self.seats):
            while True:
                f = self.have[s] + 1
                if f in self.pads[s] or (f < lim and self.dropped(f, s)):
                    self.have[s] = f
                else:
                    break

    def _live(self, now):
        return [s for s in self.peer_have if s != self.seat and not self.gone(s) and
                now - self.heard.get(s, -1e9) < LS_LOST_S]

    # -- the internet leg
    def send(self, now):
        """D_LS_EDGE's body for every other helper, or None: our pads from the lowest frame one of them lacks."""
        live = self._live(now)
        first = min(self.peer_have[s][self.seat] for s in live) + 1 if live and self.seat < self.seats else 0
        fresh = self.decided > self.sent_upto or len(self.sched) != self.sent_sched
        if not fresh and now - self.sent_t < LS_RESEND_S:
            return None
        first = max(0, min(first, self.decided + 1))
        pads = []
        if self.seat < self.seats:      # a watcher sends what it holds, so every seat resends what it lacks
            while first <= self.decided and first not in self.pads[self.seat]:
                first += 1              # our dropped frames: every helper plays them idle
            f = first
            while f <= self.decided and f in self.pads[self.seat] and len(pads) < 255:
                pads.append(self.pads[self.seat][f])
                f += 1
        s0 = 0
        if self.is_host:
            s0 = min([self.peer_nsched.get(s, 0) for s in live] or [len(self.sched)])
        sched = self.sched[s0:s0 + 64] if self.is_host else []
        relay = []
        for s in range(self.seats):     # a dropped seat's last pads, to whoever lacks them
            if s == self.seat or not self.gone(s):
                continue
            x = self._timeline(s)[-1][0]
            need = [self.peer_have[p][s] for p in live if self.peer_have[p][s] < x - 1]
            if need:
                rf = min(need) + 1
                rp = []
                while rf + len(rp) < x and rf + len(rp) in self.pads[s] and len(rp) < 255:
                    rp.append(self.pads[s][rf + len(rp)])
                if rp:
                    relay.append((s, rf, rp))
        self.sent_upto, self.sent_t, self.sent_sched = self.decided, now, len(self.sched)
        return edge_pack(dict(seat=self.seat, first=first, pads=pads, have=self.have, horizon=self.horizon,
                              budget=None if self.budget is None else self.budget * 1000, nsched=len(self.sched),
                              s0=s0, sched=sched, relay=relay), self.width)

    def receive(self, data, now):
        m = edge_unpack(data, self.seats, self.width)
        s = m["seat"]
        self.heard[s] = now
        self.rx_size[s] = len(data)
        for i, p in enumerate(m["pads"] if s < self.seats else ()):
            self._put(s, m["first"] + i, p)
        for rs, rf, rp in m["relay"]:
            if rs < self.seats and rs != self.seat:
                for i, p in enumerate(rp):
                    self._put(rs, rf + i, p)
        old = self.peer_have.get(s, [-1] * self.seats)
        self.peer_have[s] = [max(a, b) for a, b in zip(old, m["have"])]
        self.peer_nsched[s] = max(self.peer_nsched.get(s, 0), m["nsched"])
        if s < self.seats:
            self.budgets[s] = None if m["budget"] is None else m["budget"] / 1000.0
        if s == self.host_seat and not self.is_host and m["s0"] <= len(self.sched):
            for i, e in enumerate(m["sched"]):
                if m["s0"] + i >= len(self.sched):
                    self.sched.append(tuple(e))
            # the horizon only with every entry the host had: none of them can land under it
            if len(self.sched) >= m["nsched"] and m["horizon"] > self.horizon:
                self.horizon = m["horizon"]
        self._decide()

    def waiting(self):
        """(the next frame to release, the seats whose pad for it is not in), or (it, None) at the horizon or stop frame."""
        f = self.next_rel
        lim = self.horizon if self.cap is None else min(self.horizon, self.cap)
        if f >= lim:
            return f, None
        return f, [s for s in range(self.seats) if not self.dropped(f, s) and f not in self.pads[s]]

    # -- our Saturn
    def release(self):
        """(frame, bundle) for each frame now complete, in order."""
        out = []
        sync = LS_SYNC[self.width]
        while self.next_rel < self.horizon and (self.cap is None or self.next_rel < self.cap):
            f = self.next_rel
            row = []
            for s in range(self.seats):
                if self.dropped(f, s):
                    row.append(None)
                elif f in self.pads[s]:
                    row.append(self.pads[s][f])
                else:
                    break
            if len(row) < self.seats:
                break
            # a dropped seat waits at a sync point with the rest (as LsRelay's dead seats), else it is idle
            idle = sync if any(p == sync for p in row) else 0
            out.append((f, tuple(idle if p is None else p for p in row)))
            self.next_rel += 1
        # keep what a live peer may still ask for (it says what it holds) and LS_KEEP frames for the rest
        live = [s for s in self.peer_have if not self.gone(s)]
        low = min([self.next_rel] + [min(self.peer_have[p]) + 1 for p in live]) - LS_KEEP
        for p in self.pads:
            for f in [f for f in p if f < low] if len(p) > 2 * LS_KEEP else ():
                del p[f]
        return out


LP_KEYS = {"right": 0x80, "left": 0x40, "down": 0x20, "up": 0x10, "start": 0x08, "a": 0x04, "c": 0x02, "b": 0x01}
LP_PRESETS = {      # runs from lockstep's start: seat 1's way into the menu (RUN, or RUN:KEY; START by default), then the presses
    "wh": dict(start="60", first=400, n=200, gap=60, hold=3, keys="down/up", seats="1"),
    # Bomberman: START, GAME MODE, down to BATTLE GAME, A: the presses move BOMBER STADIUM's Which Mode? cursor
    "bomb": dict(start="1300/1500:a/1700:down/1730:a", first=2400, n=200, gap=60, hold=3, keys="down/up", seats="1"),
}


class LagProbe:
    """--lag-probe GAME[,key=value...]: a fixed scenario of presses at set runs (the same on every helper), each put in
    its seat's pad by that seat's helper, and each console's reaction run from its probe hook (LS_CAP_PROBE). Per press,
    R-F in runs on our console: "own" if our seat pressed, else "peer"."""

    def __init__(self, spec, width):
        game, _, rest = spec.partition(",")
        if game not in LP_PRESETS:
            raise ValueError("--lag-probe: one of %s" % ", ".join(sorted(LP_PRESETS)))
        o = dict(LP_PRESETS[game])
        for kv in filter(None, rest.split(",")):
            k, _, v = kv.partition("=")
            if k not in o:
                raise ValueError("--lag-probe: no setting %s (%s)" % (k, ", ".join(sorted(o))))
            o[k] = v if isinstance(o[k], str) else int(v)
        self.game, self.o, self.width = game, o, width
        shift = 8 if width == 2 else 0
        keys = [LP_KEYS[k] << shift for k in o["keys"].split("/")]
        seats = [int(c) - 1 for c in o["seats"]]
        self.starts = [(int(r), LP_KEYS[k or "start"] << shift)
                       for r, _, k in (x.partition(":") for x in o["start"].split("/") if x)]
        self.presses = []               # (F: the run it is pressed at, seat, bits)
        t = o["first"]
        for i in range(o["n"]):
            self.presses.append((t, seats[i % len(seats)], keys[i % len(keys)]))
            t += o["gap"] + (i * 7) % 17    # the press walks through the phases of anything periodic
        self.end_run = t
        self.R = [None] * len(self.presses)
        self.done = [False] * len(self.presses)
        self.mark0 = self.mark1 = None  # (time, run, stalls) at the first press and at the scenario's end
        self.reported = False
        self.extra = []                 # changes past the first in a press's window: runs after its press

    def bits(self, run, seat):
        """What the scenario holds on this seat's pad at this run."""
        v = 0
        for s, b in self.starts if seat == 0 else ():
            if s <= run < s + self.o["hold"]:
                v |= b
        for F, s, b in self.presses:
            if F > run:
                break
            if s == seat and run < F + self.o["hold"]:
                v |= b
        return v

    def _window(self, k):
        return self.presses[k][0], self.presses[k + 1][0] if k + 1 < len(self.presses) else self.end_run

    def update(self, feed, seat, now):
        """Take our console's new probe runs; log each press as it resolves. True once the scenario is done."""
        while feed.probe_runs:
            at = feed.probe_runs.popleft()
            for k in range(len(self.presses)):
                lo, hi = self._window(k)
                if lo < at <= hi:
                    if self.R[k] is not None:
                        self.extra.append(max(at, self.R[k]) - lo)
                    self.R[k] = at if self.R[k] is None else min(at, self.R[k])
                    break
        if self.mark0 is None and feed.run >= self.presses[0][0]:
            self.mark0 = (now, feed.run, feed.aux["stalls"])
        for k, (F, s, _) in enumerate(self.presses):
            if self.done[k]:
                continue
            _, hi = self._window(k)
            if self.R[k] is None and feed.run <= hi + 64:
                break
            self.done[k] = True
            log.info("lag probe: press %d by seat %d at run %d: %s", k, s + 1, F,
                     "no reaction" if self.R[k] is None else "run %d, R-F %d (%s)" % (
                         self.R[k], self.R[k] - F, "own" if s == seat else "peer"))
        if self.mark1 is None and feed.run >= self.end_run:
            self.mark1 = (now, feed.run, feed.aux["stalls"])
        return all(self.done) and self.mark1 is not None

    def summary(self, seat):
        def stats(v):
            v = sorted(v)
            if not v:
                return None
            at = lambda q: v[min(len(v) - 1, max(0, -(-len(v) * q // 100) - 1))]     # noqa: E731
            return dict(n=len(v), median=at(50), p90=at(90), p99=at(99), min=v[0], max=v[-1],
                        hist=dict((str(x), v.count(x)) for x in sorted(set(v))))
        out = dict(game=self.game, settings=self.o, presses=len(self.presses), resolved=sum(self.done),
                   unmoved=sum(1 for k, d in enumerate(self.done) if d and self.R[k] is None),
                   extra=dict((str(x), self.extra.count(x)) for x in sorted(set(self.extra))))
        for who, test in (("own", lambda s: s == seat), ("peer", lambda s: s != seat)):
            out[who] = stats([self.R[k] - F for k, (F, s, _) in enumerate(self.presses)
                              if self.R[k] is not None and test(s)])
        m1 = self.mark1
        if self.mark0 and m1 and m1[0] > self.mark0[0]:
            mins = (m1[0] - self.mark0[0]) / 60.0
            out.update(pauses=m1[2] - self.mark0[2], minutes=round(mins, 3),
                       pauses_per_min=round((m1[2] - self.mark0[2]) / mins, 2),
                       runs_per_s=round((m1[1] - self.mark0[1]) / (mins * 60), 2))
        return out

    def text(self, seat):
        d = self.summary(seat)
        one = lambda x: "none" if not x else "n %d median %d p90 %d p99 %d" % (     # noqa: E731
            x["n"], x["median"], x["p90"], x["p99"])
        return "lag probe %s: R-F runs own %s; peer %s; no reaction %d of %d; pauses/min %s" % (
            d["game"], one(d["own"]), one(d["peer"]), d["unmoved"], d["resolved"], d.get("pauses_per_min", "unknown"))


class Lockstep:
    """A test session from a seat list (sbhelper_session.json): the first seat's helper is the host, which starts it
    when every seat is in the switchboard on the game, gathers the pads and sends each frame's bundle to every seat."""

    edge = None                         # --sync edge's EdgeSession (_reset sets it per session)
    probe = None                        # --lag-probe's LagProbe for the session
    ctl = None                          # --debug-remote's held pad (_reset sets it per session)

    def __init__(self, links, path=None):
        self.L = links
        self.path = path
        self.cfg, self.mtime, self.next_check = None, None, 0.0
        self.rcfg = None                # a room's start: it replaces the session file while it stands
        self.last_tick = None           # when tick last ran (LS_HELD_UP_S)
        self.deliver = lambda data: False
        self._reset()
        self.reload()

    def _reset(self):
        self.sid = None
        self.edge = None                # --sync edge: this session's EdgeSession (None: the host bundles, as ever)
        self.edge_drops = {}            # ... a peer's name -> [when its last drop was logged, drops not logged since]
        self.edge_wait = None           # ... [the frame release waits at, since when, when last said]
        self.next_edge_report = 0.0     # ... the next edge state line
        self.edge_delay = None          # ... our seat's path budget (EdgeDelay)
        self.edge_seats = None          # ... the host's per-seat delays (EdgeSeats)
        self.edge_budget_t = 0.0
        self.host = False
        self.src = None                 # our Saturn's source: its pad goes in whichever port plays it
        self.srcs = []                  # source -> helper id (a room's start) or name (a session file)
        self.ports = []                 # port -> source now, as the host last said (None: an idle pad)
        self.seats = self.delay = 0
        self.width = 1
        self.game = 0
        self.relay = None
        self.feed = None
        self.pending = None             # START body for our Saturn's next POLL
        self.start_body = None          # ... as first made: given again after the boot retry (reattach)
        self.active = False             # our Saturn said GO: its bytes are game frames
        self.go_t = None
        self.boot_retry = None          # when its disc was loaded again (LS_BOOT_RETRY_S)
        self.alive_t = None             # the session's start, its GO or its reload (bytes from it: feed.last_rx)
        self.reload_sent = False        # ... a Satiator's switchboard was sent its LOAD (once)
        self.solo = False               # the host is gone: our Saturn is fed its own pad alone
        self.solo_heard = False         # ... and the host's bundles came after: logged once
        self.host_hid = None
        self.recv = {}                  # helper id -> its seat, or None for a watcher (host)
        self.acked = set()
        self.have = {}                  # helper id -> bundles it holds below this frame (host)
        self.stats = {}                 # seat -> its Saturn's counters (host)
        self.links_of = {}              # source -> its hook's queue, its ask, waits, LEAD (host; LsFeed.link)
        self.asked = {}                 # source -> its waits count when its ask was last taken (host)
        self.lowered = None             # (frame, frames) of the last lowering not yet put back (host)
        self.lower_after, self.backoff = 0.0, LS_LOWER_BACKOFF_S[0]
        self.stall_hist = {}            # source -> deque of (frame, its hook's stalls) over the last window (host)
        self.paced = None               # the sources the last lowering judged by (host; logged when it changes)
        self.need_hist = {}             # source -> deque of (frame, its ask) over the last window (host)
        self.last_hist = {}             # source -> deque of (frame, frames its pad was the last in) (host)
        self.dmode = DM_ADAPTIVE        # the delay mode acted on (host)
        self.fixed = None               # fixed: the delay it froze at (host)
        self.game_fixed = None          # the game's own delay, which no mode moves (host; ROOM_FIXED_DELAY)
        self.game_capped = False        # ... checked against every played console's hook queue
        self.t_first = None             # when bundle 0 went out (host)
        self.host_pnext = None          # the host's next pad frame, when it says (a seat)
        self.inputs = collections.OrderedDict()     # frame -> our pad, until the host's bundles cover it
        self.host_next = 0
        self.next_send = self.next_start = self.next_report = 0.0
        self.t0 = 0.0
        self.mark = None
        self.health = None              # the host's last report: dict(t, frame, fps, rows)
        self.next_health, self.health_mark = 0.0, None
        self.shared = None              # the session's shared save (b"": the host has none); None: no shared save
        self.stop = None                # every console leaves at this frame: dict(frame, game, t, done callback)
        self.left = False               # our player's A+B+C+Start was acted on
        self.end_after = None           # (why, tell): the game ended; we end once our player's A+B+C+Start is up
        self.runs = {}                  # source -> its Saturn's latest run, from its LS_IN (host)
        self.save_buf = None            # a seat: the host's save as it arrives
        self.save_got, self.save_crc = set(), 0
        self.room = False               # a room's start: a console on its disc goes back to the room if it never plays
        self.probe = None
        self.ctl = None                 # --debug-remote: dict(bits, first, last, what, done) ORed into our pad's runs

    @property
    def save_wait(self):
        """A seat still receiving the host's save: no START for our Saturn, no LS_IN (the host keeps sending)."""
        return self.save_buf is not None

    def save_start(self):
        """The LS_START tail: the shared save's length and CRC (LS_NO_SAVE: none)."""
        if self.shared is None:
            return struct.pack(">HI", LS_NO_SAVE, 0)
        return struct.pack(">HI", len(self.shared), zlib.crc32(self.shared) & 0xFFFFFFFF)

    def _send_save(self, p):
        for off in range(0, len(self.shared or b""), LS_SAVE_PIECE):
            self.L._send(D_LS_SAVE, struct.pack(">IHH", self.sid, len(self.shared), off) +
                         self.shared[off:off + LS_SAVE_PIECE], p)

    def _on_save(self, p, body):
        if self.save_buf is None or len(body) < 8 or p.hid != self.host_hid:
            return
        sid, total, off = struct.unpack(">IHH", body[:8])
        piece = body[8:]
        if sid != self.sid or total != len(self.save_buf) or off + len(piece) > total or off in self.save_got:
            return
        self.save_buf[off:off + len(piece)] = piece
        self.save_got.add(off)
        if sum(min(LS_SAVE_PIECE, total - o) for o in self.save_got) < total:
            return
        if zlib.crc32(bytes(self.save_buf)) & 0xFFFFFFFF != self.save_crc:
            log.info("lockstep %08X: the host's save failed its check; asking again", self.sid)
            self.save_got = set()
            return
        self.shared, self.save_buf = bytes(self.save_buf), None
        log.info("lockstep %08X: the host's save is here (%d bytes)", self.sid, len(self.shared))
        self._send_in()

    def reload(self):
        if not self.path:
            return
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            if self.cfg:
                log.info("lockstep: %s is gone; no session", self.path)
            self.cfg, self.mtime = None, None
            return
        if mtime == self.mtime:
            return
        self.mtime = mtime
        try:
            with open(self.path) as f:
                raw = json.load(f)
            seats = [str(s).strip().upper() for s in raw["seats"]]
            cfg = {"game": int(str(raw["game"]), 16), "seats": seats, "delay": int(raw.get("delay", LS_DELAY)),
                   "pad": int(raw.get("pad", 1)), "dmode": DELAY_MODES.index(raw.get("mode", "adaptive")),
                   "record": raw.get("record"), "replay": raw.get("replay"), "hashes": raw.get("hashes"),
                   "seed": int(str(raw["seed"]), 16) if raw.get("seed") is not None else None,
                   "pin": bool(raw.get("pin")),
                   "edge_sched": [(int(f), int(x) - 1, int(d)) for f, x, d in raw.get("edge_sched", ())]}
            if any(not 0 <= x < len(seats) or not LS_DELAY_MIN <= d <= EDGE_DELAY_MAX for _, x, d in cfg["edge_sched"]):
                raise ValueError("edge_sched: [frame, seat 1-%d, delay %d-%d], ..." % (len(seats), LS_DELAY_MIN,
                                                                                    EDGE_DELAY_MAX))
            if not 1 <= len(seats) <= LS_SEATS_MAX or len(set(seats)) != len(seats) or not 1 <= cfg["delay"] <= 60:
                raise ValueError("1-8 distinct seats and a delay of 1-60 frames")
            if cfg["pad"] not in LS_WIDTHS:
                raise ValueError("pad is the bytes per pad: %s" % " or ".join(map(str, LS_WIDTHS)))
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("lockstep: %s: %s", self.path, e)
            self.cfg = None
            return
        self.cfg = cfg
        log.info("lockstep: session file %s: game %08X, seats %s, delay %d, %d-byte pads", self.path, cfg["game"],
                 " ".join(seats), cfg["delay"], cfg["pad"])

    def _read_hold(self):
        """A file beside the session file, <session>.hold, holding a frame number: the host bundles nothing from it on
        (a bench freezes every console at one game frame for its screenshots); removing the file goes on."""
        hold = None
        try:
            with open(self.path + ".hold") as f:
                hold = int(f.read().split()[0])
        except (OSError, ValueError, IndexError, TypeError):
            pass
        if self.relay and hold != self.relay.hold and self.stop is None:
            log.info("lockstep %08X: hold %s (now at frame %d)", self.sid, hold, self.relay.next)
            self.relay.hold = hold
            self._emit()

    def configure_room(self, cfg):
        """A room started a lockstep game: game, plays (helper id or None per seat), watchers, lshost, sid, pad,
        delay, t (when it came)."""
        if self.sid is not None:
            self.end("the room started again")
        self.rcfg = cfg
        log.info("lockstep: room session %08X for %08X: %d seats (%d filled), %d watching, host %s", cfg["sid"],
                 cfg["game"], len(cfg["plays"]), sum(1 for h in cfg["plays"] if h), len(cfg["watchers"]),
                 cfg["lshost"].hex()[:8])

    def delay_mode(self):
        """The input delay mode now: the room's (its host may change it while the game runs), else the start's or the
        session file's."""
        if self.rcfg:
            r = self.L.rooms.room()
            if r is not None and r.start and r.start["sid"] == self.rcfg["sid"]:
                return r.dmode
            return self.rcfg.get("dmode", DM_ADAPTIVE)
        return self.cfg.get("dmode", DM_ADAPTIVE) if self.cfg else DM_ADAPTIVE

    def my_seat(self):
        if self.rcfg:
            return self.rcfg["plays"].index(self.L.hid) if self.L.hid in self.rcfg["plays"] else None
        name = self.L.local["name"].upper()
        return self.cfg["seats"].index(name) if self.cfg and name in self.cfg["seats"] else None

    def my_src(self):
        if self.rcfg:
            srcs = self.rcfg["plays"] + list(self.rcfg["watchers"])
            return srcs.index(self.L.hid) if self.L.hid in srcs else None
        return self.my_seat()

    @property
    def seat(self):
        """Our Saturn's port now, or None while it plays none."""
        ports = self.relay.ports if self.relay else self.ports
        return ports.index(self.src) if self.src is not None and self.src in ports else None

    def port_of(self, hid):
        ports = self.relay.ports if self.relay else self.ports
        s = self.srcs.index(hid) if hid is not None and hid in self.srcs else None
        return ports.index(s) if s is not None and s in ports else None

    def _src_name(self, s):
        h = self.srcs[s] if s is not None and s < len(self.srcs) else None
        if isinstance(h, bytes):
            return self.L.rooms.name_of(h)
        return h or ("P%d" % (s + 1) if s is not None and s < self.seats else "a watcher")

    def _in_room_session(self):
        return self.rcfg is not None and (self.L.hid in self.rcfg["plays"] or self.L.hid in self.rcfg["watchers"])

    def pending_start(self, game):
        """(game, label) for WELCOME when a session for this disc includes us, else None."""
        if self.rcfg:
            if not self._in_room_session() or self.rcfg["game"] != game:
                return None
            return game, "%d PLAYERS" % sum(1 for h in self.rcfg["plays"] if h)
        if self.my_seat() is None or self.cfg["game"] != game:
            return None
        return game, "%d PLAYERS" % len(self.cfg["seats"])

    def _peer(self, name):
        for p in self.L.peers.values():
            if p.state == "linked" and p.sess and p.name.upper() == name:
                return p
        return None

    def _begin(self, sid, game, seats, delay, src, host_hid, width=1, srcs=(), edge=False, host_seat=0):
        self._reset()
        self.sid, self.game, self.seats, self.delay, self.src, self.width = sid, game, seats, delay, src, width
        self.srcs, self.ports = list(srcs), list(range(seats))
        self.host = host_hid == self.L.hid
        self.host_hid = host_hid
        self.room = self.rcfg is not None and self.rcfg["sid"] == sid
        if self.host and self.L.my_save is not None and self.L.my_save_game == game:
            self.shared = self.L.my_save
        self.feed = LsFeed(src, seats, delay, self.L.clock, width)
        if self.L.lag_probe:
            self.probe = LagProbe(self.L.lag_probe, width)
        self.relay = LsRelay(seats, delay, self.L.clock, width, len(self.srcs)) if self.host else None
        if self.relay is not None:
            self.relay.no_show = self.no_show_s()
        if edge:
            now = self.L.clock()
            self.edge = EdgeSession(src, seats, delay, host=self.host, host_seat=host_seat, width=width, now=now)
            self.edge_delay = EdgeDelay(width=width)
            if self.host:
                self.edge_seats = EdgeSeats(seats, now)
                for f, x, d in (self.cfg or {}).get("edge_sched", ()) if not self.rcfg else ():
                    log.info("lockstep %08X: --sync edge: seat %d at delay %d from frame %d (the session file)", sid,
                             x + 1, d, self.edge.schedule(f, x, d))
            log.info("lockstep %08X: --sync edge: every helper decides its own seat's pads; no host bundles", sid)
        self.game_seed = self._replay_seed(sid) or ls_session_seed(sid)
        if not self.rcfg and self.cfg:
            self._bench_inputs(sid, seats, width)
        nm = ("%d PLAYERS" % seats).encode()
        # after the name: the session seed, the same on every seat (a switchboard that predates it ignores it)
        self.pending = struct.pack(">BIBI", 0, game, LS_MASTER, ls_start_seed(seats, width)) + nm + \
            bytes(12 - len(nm)) + struct.pack(">I", self.game_seed)
        self.start_body = self.pending
        self.t0 = self.alive_t = self.L.clock()
        log.info("lockstep %08X: %s of %d, delay %d, game %08X, %d-byte pads; %s; START waits for our Saturn's "
                 "POLL", sid, "seat %d" % (src + 1) if src < seats else "watching", seats, delay, game, width,
                 "we are the host" if self.host else "host %s" % host_hid.hex()[:8])

    def _replay_seed(self, sid):
        """A bench session plays again with the recording's game seed, not one from its own session id: a game that
        seeds its RNG with it (Winter Heat's slRandom) is otherwise another game, whatever the bundles (rehearsal 3).
        The session file's "seed", else its replay file's "# seed"; None: the session's own."""
        if self.rcfg or not self.cfg:
            return None
        seed = self.cfg.get("seed")
        if seed is None and self.cfg.get("replay"):
            try:
                seed = ls_rec_seed(self.cfg["replay"])
            except (OSError, ValueError):
                seed = None
        if seed is not None:
            log.info("lockstep %08X: the game seed is the recording's, %08X", sid, seed)
        return seed

    def _bench_inputs(self, sid, seats, width):
        """A session file's "replay": every seat's bundles from an lsrec file (notes/design.md, *Recorded inputs*), so
        a match plays again identically; "record": this session's bundles to one (both the host's); "hashes": our
        console's state hashes to a file ("%08X" in a name: the session), on every seat (#20: only the host's was)."""
        try:
            if self.relay is not None and self.cfg.get("replay"):
                n, w, rows = ls_rec_load(self.cfg["replay"])
                if (n, w) != (seats, width):
                    raise ValueError("it has %d seats of %d bytes; the session %d of %d" % (n, w, seats, width))
                self.relay.replay = rows
                log.info("lockstep %08X: every seat replays %s (%d bundles)", sid, self.cfg["replay"], len(rows))
            if self.relay is not None and self.cfg.get("record"):
                path = self.cfg["record"].replace("%08X", "%08X" % sid)
                self.relay.record = LsRecorder(path, seats, width, seed=self.game_seed)
                log.info("lockstep %08X: bundles recorded to %s", sid, path)
            if self.cfg.get("hashes"):
                self.feed.hash_log = open(self.cfg["hashes"].replace("%08X", "%08X" % sid), "w", buffering=1)
        except (OSError, ValueError, IndexError) as e:
            log.warning("lockstep %08X: session file's record / replay: %s", sid, e)

    def go(self, game):
        if not self.pending or game != self.game:
            return False
        self.pending, self.active = None, True
        self.go_t = self.alive_t = self.L.clock()
        self.mark = (self.go_t, 0, 0, 0)
        L = self.L
        if self.rcfg and L.want == game:
            L.want_done_t = max(L.want_t, L.want_done_t)
            L.want, L.want_until, L.want_launch = 0, None, False    # the room's start is used up
        log.info("lockstep %08X: our Saturn said GO", self.sid)
        self.L.set_local(where=W_PLAYING, partner=self.host_hid if not self.host else self.L.hid)
        return True

    def no_show_s(self):
        """The session game's wait for a seat's first run (game_no_show_s), by the room's title when it plays it."""
        r = self.L.rooms.room()
        return game_no_show_s(r.title if r is not None and r.game == self.game else "", self.game)

    def alive_at(self):
        """When our Saturn last showed life in this session: the session's start, its GO, a reload, any byte from it."""
        return max(self.alive_t, self.feed.last_rx) if self.feed is not None else self.alive_t

    def _boot_check(self, now):
        """Our Saturn's game has sent no run and our Saturn no byte for LS_BOOT_RETRY_S since its GO: load its disc
        again, once."""
        if not self.active or self.feed.run >= 0 or self.boot_retry is not None or \
                now - self.alive_at() < LS_BOOT_RETRY_S:
            return
        self.boot_retry = now
        how = self.L.retry_boot(self.game)
        if how == "load_core":          # a Satiator's LOAD waits for its call back, which is life when it comes
            self.alive_t = now
        log.info("lockstep %08X: our Saturn's game sent no run and our Saturn nothing in %.0f s; %s", self.sid,
                 LS_BOOT_RETRY_S, "its disc loads again (%s)" % how if how else "nothing here can load its disc again")

    def saturn_spoke(self):
        """A frame from our Saturn on the helper call (its menu or switchboard calling back) is life."""
        if self.sid is not None and self.alive_t is not None:
            self.alive_t = max(self.alive_t, self.L.clock())

    def reattach(self):
        """Our Saturn is back on the call (HELLO, or its call ended) after the boot retry, its game never having run:
        a seat's session waits for it with START again. False otherwise (the caller ends the session as before)."""
        if self.sid is None or self.host or self.boot_retry is None or self.feed.run >= 0 or self.solo or \
                self.stop is not None:
            return False
        if self.active:
            log.info("lockstep %08X: our Saturn is back before its game ran: START again on its next POLL", self.sid)
        self.pending, self.active, self.t0 = self.start_body, False, self.L.clock()
        return True

    def reloading(self):
        """The game our Saturn must boot again after the boot retry (a LOAD for a Satiator), else 0."""
        return self.game if self.sid is not None and self.boot_retry is not None and self.pending else 0

    def end(self, why, tell=True, over=True):
        if self.sid is None:
            return
        sid, stop = self.sid, self.stop
        log.info("lockstep %08X ended (%s): %s", self.sid, why, self.summary())
        if self.probe and self.feed and self.feed.probe and not self.probe.reported:
            log.info("lag probe summary %s", json.dumps(self.probe.summary(self.seat), sort_keys=True))
        if self.relay and self.relay.record:
            self.relay.record.close()
        if self.feed and self.feed.keepalive:
            log.info("lockstep %08X: our Saturn's longest silence %.2f s", self.sid, self.feed.max_quiet)
        if self.room and self.pending and not self.active and over:
            self.L.start_cancelled(self.game, why)      # never GO: no game to leave, its switchboard is told
        elif stop is not None:
            self._leave_for(stop)
        elif self.active and over:
            self.L.on_game_over(self.game, why)
        if self.rcfg and self.rcfg["sid"] == self.sid:
            self.rcfg = None
        if tell:
            body = struct.pack(">IB", self.sid, 0) if stop is None or stop.get("own") else \
                struct.pack(">IBI", self.sid, LS_END_SWITCH, stop["game"])
            for hid in ([self.host_hid] if not self.host else list(self.recv)):
                p = self.L.peers.get(hid)
                if p and p.sess:
                    for _ in range(3):
                        self.L._send(D_LS_END, body, p)
        self._reset()
        self.L.rooms.on_session_end(sid, why)

    def _leave_for(self, stop):
        """The session ends for a switch, or back to the room (game LOBBY_PICK): a hook that can reset its console does
        so when this helper does not load the next disc (or the lobby disc) itself (a launcher)."""
        f = self.feed
        if not (self.active and f is not None):
            return
        back = stop["game"] == LOBBY_PICK
        if back:
            self.L.set_returning(True)
        if self.L.leave_to_room() if back else not self.L.hook_reset(stop["game"]):
            log.info("lockstep %08X: our Saturn leaves at run %d (stop frame %s); the launcher loads the %s", self.sid,
                     f.run, stop["frame"], "lobby disc" if back else "next disc")
        elif f.can_reset:
            log.info("lockstep %08X: our Saturn's hook resets the console at run %d (stop frame %s)", self.sid, f.run,
                     stop["frame"])
            for _ in range(3):
                self.deliver(ls_reset())
        else:
            self.L.reset_needed = True          # nothing here can reset it: its player must
            log.info("lockstep %08X: our Saturn leaves at run %d (stop frame %s); its hook cannot reset it", self.sid,
                     f.run, stop["frame"])

    def back_to_room(self):
        """The game ends with no stop frame: our console goes back to the room when the session ends."""
        if self.sid is not None and self.stop is None:
            self.stop = dict(frame=None, game=LOBBY_PICK, t=self.L.clock(), own=True)

    def on_release(self, why=None, tell=True):
        """Our player's leave, and an end of the game (why), act once A+B+C+Start is up: a console reset with it held
        boots to the BIOS CD player."""
        if why:
            self.end_after = (why, tell)
        f = self.feed
        if f is not None and f.leave_held(self.L.clock()):
            return
        if self.end_after:
            self.end(*self.end_after)
        elif f is not None and f.leaving and not self.left:
            self.our_player_left()

    def our_player_left(self):
        """Our player pressed A+B+C+Start (the hook's LEAD): the host (the room's host whenever it plays) ends the game
        for everyone at one frame, back to the room; anyone else leaves alone and its port plays on as an idle pad."""
        if self.left or not self.active or self.stop is not None:
            return
        self.left = True
        if self.host and self.relay is not None:
            log.info("lockstep %08X: our player, the host, ends the game for everyone", self.sid)
            self.stop_all(LOBBY_PICK, None)
            return
        log.info("lockstep %08X: our player leaves; the others play on with an idle pad in our port", self.sid)
        self.stop = dict(frame=None, game=LOBBY_PICK, t=self.L.clock(), own=True)
        self.end("our player left the game")

    def stop_all(self, game, done):
        """Host: bundle nothing past the next frame, so every console stops at the same run; once each has reached it
        (or LS_STOP_S), the session ends for a switch and done() runs. Returns that frame, or None (not the host)."""
        if not (self.host and self.relay is not None and self.sid is not None):
            return None
        now = self.L.clock()
        if self.stop is not None:
            self.stop.update(game=game, done=done)
            return self.stop["frame"]
        if self.edge is not None:       # edge: no host bundles; every console stops at the host's horizon
            self.edge.hold(self.edge.horizon)
            frame = self.edge.horizon
        else:
            f = self.relay.next
            self.relay.hold = f if self.relay.hold is None else min(self.relay.hold, f)
            frame = self.relay.hold
        self.stop = dict(frame=frame, game=game, t=now, done=done, sent=0.0)
        frame = self.stop["frame"]
        log.info("lockstep %08X: every console stops at frame %d (next game %08X)", self.sid, frame, game)
        self._stop_tick(now)
        return frame

    def _stopped(self):
        """Sources in the session that have not reached the stop frame (those never heard from are not waited on)."""
        st, r = self.stop, self.relay
        heard = {self.recv[h] for h in self.acked if h in self.recv}
        out = []
        for s in range(len(self.srcs)):
            if s in r.dead or (s != self.src and s not in heard) or (s == self.src and not self.active):
                continue
            run = self.feed.run if s == self.src else self.runs.get(s, -1)
            if 0 <= run < st["frame"] or (run < 0 and s != self.src and s not in self.runs):
                out.append(s)
        return out

    def _stop_tick(self, now):
        st = self.stop
        if now - st["sent"] >= LS_START_S:
            st["sent"] = now
            body = struct.pack(">III", self.sid, st["frame"], st["game"])
            for hid in self.recv:
                p = self.L.peers.get(hid)
                if p and p.sess:
                    self.L._send(D_LS_STOP, body, p)
        late = self._stopped()
        if late and now - st["t"] < LS_STOP_S or self.feed is not None and self.feed.leave_held(now):
            return
        if late:
            log.info("lockstep %08X: %s did not reach frame %d in %.0f s; the switch goes on", self.sid,
                     ", ".join(self._src_name(s) for s in late), st["frame"], LS_STOP_S)
        else:
            log.info("lockstep %08X: every console is at frame %d after %.2f s", self.sid, st["frame"], now - st["t"])
        done = st["done"]
        self.end("the host switches the game")
        if done:
            done()

    def _p1_name(self):
        ports = self.relay.ports if self.relay else self.ports
        s = ports[0] if ports else None
        return self._src_name(s) if s is not None and s < len(self.srcs) and self.srcs[s] else ""

    def title_prompt(self):
        """What our player waits for at a game's title, or None: P1's START (TITLE_START games, before P1 pressed it)."""
        f = self.feed
        if self.sid is None or not self.active or f is None or f.p1_start is not None:
            return None
        title = (self.L.title_for(self.game) or "").upper()
        if not any(k in title for k in TITLE_START):
            return None
        name = self._p1_name()
        if not name:
            return None
        if self.seat == 0:
            return "Press START on your Saturn to begin"
        return "Waiting for %s to press START" % name

    def seat_left(self, src, why, news=("%s left - playing on as an idle pad", "%s left: an idle pad now")):
        """Host: a console left the game; the rest play on with an idle pad in its port, if it plays one."""
        name = self._src_name(src)
        port = self.relay.ports.index(src) if src in self.relay.ports else None
        if port is None:
            log.info("lockstep %08X: %s, watching: %s at frame %d", self.sid, name, why, self.relay.next)
            return
        log.info("lockstep %08X: seat %d (%s): %s at frame %d; it plays on as an idle pad", self.sid, port + 1, name, why,
                 self.relay.next)
        self.L.rooms.game_news(news[0] % name, news[1] % name)

    def seat_gone(self, seat):
        """Whether a seat of our session has been given up on (it plays as an idle pad): the host's own count, else its
        last report."""
        r = self.relay
        if r is None:
            rows = self.health["rows"] if self.health else []
            return seat < len(rows) and rows[seat]["gone"]
        s = r.ports[seat] if seat < len(r.ports) else None
        return s is not None and s in r.dead and seat not in r.absent

    def summary(self):
        f = self.feed
        s = "frame %d" % (self.relay.next if self.relay else self.host_next)
        if self.relay:
            s += ", delay %d" % (self.delay + self.relay.shift)
        elif self.health:
            s += ", delay %d" % self.health["delay"]
        if f:
            s += "; our Saturn: run %d, %d packets, %d B up, %d B down, lead %.1f, %d runs began before their " \
                 "bundle was sent, %d go-backs (%d bundles resent), %d runs filled, %d bad packets, round trip %s, loop %s, hook %s; its " \
                 "counts: stalls %d, drops %d, rx errors %d" % (
                     f.run, f.packets, f.up_bytes, f.down_bytes, f.lead_sum / max(1, f.lead_n), f.unsent, f.naks,
                     f.resent, f.gaps, f.parser.bad, "%.0f ms" % (f.rtt * 1000) if f.rtt else "unknown",
                     "%.0f ms" % (f.loop * 1000) if f.loop else "unknown", f.hook_text(), f.aux["stalls"], f.aux["drops"], f.aux["rx_bad"])
        if self.relay:
            r = self.relay
            s += "; desyncs %d%s%s; seats given up %s; late pads %d; last pad in by seat %s; seats %s" % (
                r.desync, " (first at frame %d: %r)" % r.first_desync if r.first_desync else "", r.parts_text(),
                sorted(x + 1 for x in r.dead) or "none", r.late, "/".join(map(str, r.last)),
                " ".join("%s:%s" % (k + 1 if isinstance(k, int) else k, "/".join(str(v.get(x, "-")) for x in LS_AUX[1:]))
                         for k, v in sorted(self.stats.items(), key=lambda kv: str(kv[0]))))
        if self.probe and f and f.probe:
            s += "; " + self.probe.text(self.seat)
        return s

    # -- our Saturn --

    def from_saturn(self, data):
        f = self.feed
        if not f:
            return
        new = f.feed(data)
        if self.ctl is not None:
            new = self._ctl_runs(new)
        if self.probe:
            new = self._probe(new)
        self.stats[self.src] = dict(f.aux)
        self.on_release()
        if self.feed is None:
            return
        if self.edge is not None:
            for frame, pad in new:
                self.edge.own(frame - self.delay, pad)
            self._edge_tick(self.L.clock())
        elif self.host:
            for frame, pad in new:
                self.relay.put(self.src, frame, pad)
            self.relay.parts = self.relay.parts or f.parts     # every console runs the host's disc
            for fr, h in f.hashes:
                self.relay.put_hash(self.src, fr, h)
            f.hashes = []
            self._emit()
        else:
            for frame, pad in new:
                self.inputs[frame] = pad
            if self.solo:
                self._solo()
            elif new:
                self._send_in()
        self.pump()

    def ctl_pad(self, pad, fields, what):
        """--debug-remote in a game: `pad` (smpcpad.h bits) ORed into our Saturn's own pad for its next `fields` runs
        before the pad leaves this helper, so every console plays it; A+B+C+Start is our player's leave, as the hook's
        LEAD bit. The ctl answer."""
        f = self.feed
        if not getattr(self.L, "debug_remote", False):
            return "error: the remote pad in a game needs --debug-remote"
        if f is None or not self.active or self.sid is None or self.stop is not None or self.left:
            return "error: no lockstep game running for our Saturn"
        if self.width == LS_TRANSPORT:
            return "error: this game's slot is its own protocol, not a pad"
        if self.seat is None:
            return "error: our Saturn plays no seat (a watcher)"
        bits = pad & 0xFF if self.width == 1 else (pad & 0xFF) << 8 | pad >> 8 & 0xFF     # R L D U St A C B first
        first = f.run + 1
        if fields <= 0:
            self.ctl = None
            return "ok %s: nothing held" % what
        self.ctl = dict(bits=bits, first=first, last=first + fields - 1, what=what, done=[])
        log.info("lockstep %08X: ctl %s: our seat %d's pad ORs %0*X on runs %d-%d", self.sid, what, self.seat + 1,
                 2 * self.width, bits, first, first + fields - 1)
        return "ok %s: our seat %d, runs %d-%d" % (what, self.seat + 1, first, first + fields - 1)

    def _ctl_runs(self, new):
        c, f, now = self.ctl, self.feed, self.L.clock()
        leave = LS_LEAVE_PAD[self.width]
        sync = LS_SYNC[self.width]
        out = []
        for fr, pad in new:
            r = fr - f.delay
            if c["first"] <= r <= c["last"] and pad != sync:
                if c["bits"] & leave == leave:
                    if not f.leaving:
                        f.leaving, f.leave_t = True, now
                        log.info("lockstep: our player pressed A+B+C+Start at run %d: leaving the game (ctl)", r)
                    pad = 0
                else:
                    pad |= c["bits"]
                c["done"].append(r)
            out.append((fr, pad))
        if c["bits"] & leave == leave and f.leaving:
            f.leave_down = f.run < c["last"]
        if f.run >= c["last"]:
            d = c["done"]
            log.info("lockstep %08X: ctl %s: done, on runs %s", self.sid, c["what"],
                     "%d-%d (%d)" % (d[0], d[-1], len(d)) if d else "none")
            self.ctl = None
        return out

    def _probe(self, new):
        """--lag-probe: the scenario's presses for our seat go in our pads (pad frame = run + delay), as if our Saturn
        had read them; our console's reactions are taken, and the summary logged once the scenario is done."""
        f, p, seat = self.feed, self.probe, self.seat
        sync = LS_SYNC[self.width]
        if seat is not None:
            new = [(fr, pad if pad == sync else pad | p.bits(fr - f.delay, seat)) for fr, pad in new]
        if not f.probe and f.run >= p.presses[0][0] and not p.reported:
            p.reported = True
            log.info("lag probe: our Saturn's hook sends no probe (not a PROBE=1 build): reactions unknown")
        if f.probe and p.update(f, seat, self.L.clock()) and not p.reported:
            p.reported = True
            log.info("%s", p.text(seat))
            log.info("lag probe summary %s", json.dumps(p.summary(seat), sort_keys=True))
        return new

    def pump(self):
        f = self.feed
        if not f:
            return
        for frames, hexd in f.digests:
            log.info("lockstep %08X: bundles 0-%d digest %s", self.sid, frames - 1, hexd)
        f.digests = []
        if self.active:
            data = f.out()
            if data:
                self.deliver(data)

    # -- host --

    def _emit(self):
        r = self.relay
        shift = r.shift
        frames = r.emit()
        if r.breaks and r.shift != shift:
            log.info("lockstep %08X: input delay %d -> %d frames at frame %d (at a break)", self.sid, r.delay + shift,
                     r.delay + r.shift, r.changed)
        if not frames:
            return
        if self.t_first is None:
            self.t_first = self.L.clock()
        for fr in frames:
            self.feed.add(fr, self.relay.bundles[fr], self.relay.pframes.get(fr), self.relay.lead_of(fr, self.src))
        for hid in self.recv:
            self._send_bundles(hid, max(self.have.get(hid, 0), self.relay.next - LS_REDUNDANT))
        self.pump()

    def _send_bundles(self, hid, first):
        """Bundles from first on (at most 32), or the newest one as a keepalive."""
        p = self.L.peers.get(hid)
        r = self.relay
        src = self.recv.get(hid)
        first = min(max(first, next(iter(r.bundles), 0)), r.next - 1)
        if p is None or not p.sess or first < 0 or src in r.dead:
            return
        rows = [r.bundles[f] for f in range(first, min(r.next, first + 32))]
        # after the rows: the next pad frame, which runs behind the bundles once the host has added delay; then the
        # seat's lead on each row, ms (FFFF: not known)
        lead = lambda f: r.lead_of(f, src)      # noqa: E731
        self.L._send(D_LS_BUNDLE, struct.pack(">IIBB", self.sid, first, len(rows), r.seats) + b"".join(rows) +
                     struct.pack(">I", r.pnext) + b"".join(struct.pack(">H", 0xFFFF if lead(f) is None else min(
                         int(lead(f) * 1000), 0xFFFE)) for f in range(first, first + len(rows))), p)

    def _on_in(self, p, body):
        if not self.host or len(body) < 18:
            return
        sid, seat, have, first, n = struct.unpack(">IBIIB", body[:14])
        if sid != self.sid or self.recv.get(p.hid) != seat:
            return
        self.acked.add(p.hid)
        self.have[p.hid] = max(self.have.get(p.hid, 0), have)
        edge = self.edge is not None    # edge: no relay; a seat's D_LS_IN brings its run (the stop) and its counts
        if not edge:
            self.relay.heard_from(seat)     # every console's pads come in: a watcher's are played once a port takes it
        w = self.width
        if len(body) < 14 + n * w + 7:
            return
        for i in range(n if not edge else 0):
            self.relay.put(seat, first + i, int.from_bytes(body[14 + i * w:14 + (i + 1) * w], "big"))
        off = 14 + n * w
        stalls, drops, rx_bad, nh = struct.unpack(">HHHB", body[off:off + 7])
        self.stats[seat] = {"stalls": stalls, "drops": drops, "rx_bad": rx_bad}
        off += 7
        for i in range(nh):
            if off + 5 > len(body):
                break
            fr, h = struct.unpack(">IB", body[off:off + 5])
            if not edge:
                self.relay.put_hash(seat, fr, h)
            off += 5
        if off + 2 <= len(body):        # after the hashes: its hook's queue (A6: 32) and the delay it asks for
            fl, need = body[off], body[off + 1]
            link = dict(queue=LS_QUEUE2 if fl & 1 else LS_QUEUE, need=need, waits=None, wait_run=0, held=None,
                        held_from=0)
            if fl & 2 and off + 12 <= len(body):    # then its waits, the last one's run and its hook's LEAD
                waits, wait_run, held, held_from = struct.unpack(">BIBI", body[off + 2:off + 12])
                link.update(waits=waits, wait_run=wait_run, held=None if held == 0xFF else held, held_from=held_from)
            if fl & 4 and off + 16 <= len(body):    # then its Saturn's latest run
                run = struct.unpack(">I", body[off + 12:off + 16])[0]
                self.runs[seat] = -1 if run == 0xFFFFFFFF else run
            if fl & 8 and off + 18 <= len(body):    # then how long ago its Saturn last showed life, 0.1 s
                quiet = struct.unpack(">H", body[off + 16:off + 18])[0]
                self.relay.seen_alive(seat, self.L.clock() - quiet / 10.0)
            self.links_of[seat] = link
        if not edge:
            self._emit()

    # -- a seat --

    def _send_in(self):
        p = self.L.peers.get(self.host_hid)
        if p is None or not p.sess or self.save_wait:
            return
        done = self.host_next if self.host_pnext is None else self.host_pnext
        for fr in [fr for fr in self.inputs if fr < done]:
            del self.inputs[fr]
        frames = list(self.inputs.items())[:64]
        first = frames[0][0] if frames else self.host_next
        f = self.feed
        hashes = f.hashes[-4:]
        f.hashes = f.hashes[-4:]
        body = struct.pack(">IBIIB", self.sid, self.src, f.have, first,
                           len(frames)) + ls_row([x[1] for x in frames], self.width)
        body += struct.pack(">HHHB", f.aux["stalls"] & 0xFFFF, f.aux["drops"] & 0xFFFF, f.aux["rx_bad"] & 0xFFFF,
                            len(hashes)) + b"".join(struct.pack(">IB", fr, h) for fr, h in hashes)
        lk = f.link()
        body += bytes([int(f.v2) | 14, min(f.need, 255)]) + struct.pack(
            ">BIBIIH", lk["waits"] & 0xFF, lk["wait_run"], 0xFF if lk["held"] is None else lk["held"], lk["held_from"],
            f.run & 0xFFFFFFFF, min(int((self.L.clock() - self.alive_at()) * 10), 0xFFFE))
        self.L._send(D_LS_IN, body, p)
        self.next_send = self.L.clock() + LS_RESEND_S

    def _on_bundle(self, p, body):
        if self.host or p.hid != self.host_hid or len(body) < 10:
            return
        if self.solo:                   # our Saturn plays its own rows now: a host back must not mix its rows in
            if not self.solo_heard:
                self.solo_heard = True
                log.info("lockstep %08X: the host's bundles came back after we went solo; ignored", self.sid)
            return
        sid, first, n, seats = struct.unpack(">IIBB", body[:10])
        row = seats * self.width
        if sid != self.sid or seats != self.seats or len(body) < 10 + n * row:
            return
        # the trailer is the pad frame after the host's newest bundle; with fewer than 32 rows that is our last row, so
        # each row plays that less the rows after it (a row before a change made within this packet is out by the
        # change: each frame keeps its first copy's, and that is mostly the one sent as it was bundled)
        pnext = struct.unpack(">I", body[10 + n * row:14 + n * row])[0] if len(body) >= 14 + n * row else None
        shift = first + n - pnext if pnext is not None and n < 32 else None
        off = 14 + n * row             # then our lead on each row (an older host: none)
        leads = struct.unpack(">%dH" % n, body[off:off + 2 * n]) if len(body) >= off + 2 * n else (0xFFFF,) * n
        for i in range(n):
            self.feed.add(first + i, body[10 + i * row:10 + (i + 1) * row], None if shift is None else first + i - shift,
                          None if leads[i] == 0xFFFF else leads[i] / 1000.0)
        self.host_next = max(self.host_next, first + n)
        if pnext is not None:
            self.host_pnext = max(self.host_pnext or 0, pnext)
        self.pump()

    def _solo(self):
        f = self.feed
        if self.seat is None:
            while f.have <= f.run + self.delay:
                f.add(f.have, bytes(self.seats * self.width))
            return
        while True:
            fr = f.have
            if fr >= self.delay and fr not in self.inputs:
                break
            pads = [0] * self.seats
            pads[self.seat] = self.inputs.get(fr, 0) if fr >= self.delay else 0
            f.add(fr, ls_row(pads, self.width))
            self.inputs.pop(fr, None)

    def _on_start(self, p, body):
        if len(body) < 11 or not (self.cfg or self.rcfg):
            return
        sid, game, seats, delay, seat = struct.unpack(">IIBBB", body[:11])
        width = body[11] & 0x7F if len(body) > 11 else 1
        edge = len(body) > 11 and bool(body[11] & 0x80) and self.L.sync == "edge"
        srcs = ()
        if self.rcfg:
            c, mine = self.rcfg, self.my_seat()
            # a watcher takes the source the host gave it: the watchers' order may still be settling here
            ok = seat == mine if mine is not None else self.L.hid in c["watchers"] and len(c["plays"]) <= seat < SEAT_NONE
            if (p.hid != c["lshost"] or sid != c["sid"] or not self._in_room_session() or seats != len(c["plays"]) or
                    width != c["pad"] or not ok):
                if sid != self.sid:
                    log.info("lockstep: START from %s does not match our room's start; ignored", p.label())
                return
            srcs = c["plays"] + list(c["watchers"])
        elif p.name.upper() != self.cfg["seats"][0] or seat != self.my_seat() or seats != len(self.cfg["seats"]) or \
                width != self.cfg["pad"]:
            log.info("lockstep: START from %s does not match our session file; ignored", p.label())
            return
        if sid != self.sid:
            if self.L.local["where"] != W_SWITCHBOARD or self.L.local["game"] != game:
                return              # not ready for it: the host repeats it
            if self.sid is not None:
                self.end("a new session", tell=False)
            hs = srcs.index(p.hid) if srcs and p.hid in srcs else 0
            self._begin(sid, game, seats, delay, seat, p.hid, width, srcs or self.cfg["seats"], edge=edge,
                        host_seat=hs)
            if len(body) >= 18:
                total, crc = struct.unpack(">HI", body[12:18])
                if total == 0:
                    self.shared = b""
                elif total != LS_NO_SAVE and total <= SAVE_MAX:
                    self.save_buf, self.save_crc = bytearray(total), crc
        if self.edge is None:
            self._send_in()

    def _edge_peers(self):
        """Every other player's helper in this session (--sync edge sends each one our decided pads)."""
        hids = []
        if self.host:
            hids = list(self.recv)
        elif self.rcfg:
            hids = [h for h in self.rcfg["plays"] + list(self.rcfg["watchers"]) if h and h != self.L.hid]
        elif self.cfg:
            for i, nm in enumerate(self.cfg["seats"]):
                p = self._peer(nm) if i != self.src else None
                if p is not None:
                    hids.append(p.hid)
        return [p for p in (self.L.peers.get(h) for h in hids) if p is not None and p.sess]

    def _edge_measure(self, now):
        """Our seat's legs into its EdgeDelay; the host's per-seat delays every EDGE_WINDOW_S and its drops."""
        e, ed, f = self.edge, self.edge_delay, self.feed
        ed.reads = 2 if f.read2 else 1
        while f.rtt_samples:
            ed.modem(*f.rtt_samples.popleft())
        while f.lead_samples:
            ed.lead(*f.lead_samples.popleft())
        while f.fifo_samples:
            ed.fifo(*f.fifo_samples.popleft())
        for p in self._edge_peers():
            while p.rtt_samples:
                ed.internet(*p.rtt_samples.popleft())
        if now - self.edge_budget_t >= 1.0:
            self.edge_budget_t = now
            e.budget = ed.budget(now, e.delay_at(e.horizon, e.seat)) if e.seat < e.seats else None
        if not self.host:
            return
        if self.game_fixed is None and self.delay_mode() == DM_ADAPTIVE:
            budgets = [e.budget if s == e.seat else e.budgets.get(s) for s in range(e.seats)]
            for s, d in self.edge_seats.evaluate(now, e.own_next, budgets,
                                                 [e.delay_at(e.horizon, s) for s in range(e.seats)]):
                log.info("lockstep %08X: --sync edge: seat %d's delay %d -> %d from frame %d (its path %s)", self.sid,
                         s + 1, e.delay_at(e.horizon, s), d, e.schedule(e.horizon, s, d),
                         "unknown" if budgets[s] is None else "%.0f ms" % (budgets[s] * 1000))
        for s in range(e.seats):
            heard = e.heard.get(s)
            if s == e.seat or e.gone(s) or now - (e.t0 + self.no_show_s() if heard is None else heard) < LS_LOST_S:
                continue
            x = e.drop(s)
            name = self._src_name(s)
            log.info("lockstep %08X: --sync edge: seat %d (%s): its helper silent %.0f s; an idle pad from frame %d",
                     self.sid, s + 1, name, LS_LOST_S, x)
            self.L.rooms.game_news("%s left - playing on as an idle pad" % name, "%s left: an idle pad now" % name)

    def _edge_tick(self, now):
        e = self.edge
        if self.feed is not None and self.edge_delay is not None:
            self._edge_measure(now)
        body = e.send(now)
        if body is not None:
            for p in self._edge_peers():
                self.L._send(D_LS_EDGE, struct.pack(">I", self.sid) + body, p)
        for f, row in e.release():
            self.feed.add(f, ls_row(list(row), self.width), f)
        self.pump()
        self._edge_watch(now)
        if now >= self.next_edge_report:
            self.next_edge_report = now + LS_REPORT_S
            log.info("lockstep %08X: %s", self.sid, self.edge_text(now))

    def _edge_name(self, s):
        return "P%d %s" % (s + 1, self._src_name(s)) if s < self.seats else "W%d %s" % (s - self.seats + 1,
                                                                                        self._src_name(s))

    def edge_text(self, now):
        """--sync edge's state line (periodic and `ctl edge`): ours, what we hold of each seat, each peer's."""
        e = self.edge
        held = " ".join("P%d %d" % (s + 1, e.have[s]) for s in range(e.seats))
        peers = []
        for s in sorted(e.peer_have):
            heard = e.heard.get(s)
            peers.append("%s has %s, heard %s, last %s B" % (
                self._edge_name(s), "/".join(str(x) for x in e.peer_have[s]),
                "%.1f s ago" % (now - heard) if heard is not None else "never", e.rx_size.get(s, "-")))
        drops = ", ".join("%s %d" % (n, d[2]) for n, d in sorted(self.edge_drops.items())) or "none"
        return ("edge state: seat %s, decided %d, released to %d, horizon %d%s; held %s; peers: %s; dropped: %s" % (
            e.seat + 1 if e.seat < e.seats else "none (watching)", e.decided, e.next_rel - 1, e.horizon,
            "" if e.cap is None else ", stop frame %d" % e.cap, held, "; ".join(peers) or "none heard", drops))

    def _edge_watch(self, now):
        """A release that waits over EDGE_STALL_S: its frame and the seats it lacks (again each LS_REPORT_S)."""
        f, missing = self.edge.waiting()
        w = self.edge_wait
        if w is None or w[0] != f:
            self.edge_wait = [f, now, None]
            return
        if self.edge.cap is not None and f >= self.edge.cap:
            return                      # the stop frame: no frame past it is meant to come
        if now - w[1] >= EDGE_STALL_S and (w[2] is None or now - w[2] >= LS_REPORT_S):
            w[2] = now
            if missing is None:
                who = "the lockstep host's horizon %d" % self.edge.horizon
            else:
                who = ", ".join("seat %d (%s)" % (s + 1, self._src_name(s)) for s in missing) or "nothing"
            log.info("lockstep %08X: release stalled at frame %d waiting on %s for %.1f s", self.sid, f, who, now - w[1])

    def _edge_dropped(self, p, body, err):
        """A D_LS_EDGE of our session that edge_unpack refused: logged (rate-limited per sender), never silent."""
        now, name = self.L.clock(), p.name if p is not None else "?"
        d = self.edge_drops.setdefault(name, [None, 0, 0])      # last logged, not logged since, total
        d[2] += 1
        if d[0] is not None and now - d[0] < EDGE_DROP_LOG_S:
            d[1] += 1
            return
        more = " (%d more dropped since)" % d[1] if d[1] else ""
        d[0], d[1] = now, 0
        log.info("lockstep %08X: dropped a D_LS_EDGE from %s: %s %s (%d B, first %s)%s", self.sid, name,
                 type(err).__name__, err, len(body) - 4, body[4:20].hex(), more)

    def _on_edge(self, p, body):
        if self.edge is None or len(body) < 4 or struct.unpack(">I", body[:4])[0] != self.sid:
            return
        if self.host:
            self.acked.add(p.hid)       # it took our START
        try:
            self.edge.receive(body[4:], self.L.clock())
        except (struct.error, IndexError, ValueError) as err:
            self._edge_dropped(p, body, err)
            return
        self._edge_tick(self.L.clock())

    def on_datagram(self, dtype, p, body):
        if dtype == D_LS_START:
            self._on_start(p, body)
        elif dtype == D_LS_IN:
            self._on_in(p, body)
        elif dtype == D_LS_BUNDLE:
            self._on_bundle(p, body)
        elif dtype == D_LS_HEALTH:
            self._on_health(p, body)
        elif dtype == D_LS_MAP:
            self._on_map(p, body)
        elif dtype == D_LS_SEAT:
            self._on_seat(p, body)
        elif dtype == D_LS_SAVE:
            self._on_save(p, body)
        elif dtype == D_LS_EDGE:
            self._on_edge(p, body)
        elif dtype == D_LS_STOP and len(body) >= 12 and not self.host and p.hid == self.host_hid:
            sid, frame, game = struct.unpack(">III", body[:12])
            if sid == self.sid and self.stop is None:
                self.stop = dict(frame=frame, game=game, t=self.L.clock())
                if self.edge is not None:   # no frame at or past it is released here either
                    self.edge.hold(frame)
                log.info("lockstep %08X: the host stops every console at frame %d (next game %08X); our Saturn is at "
                         "run %d", sid, frame, game, self.feed.run if self.feed else -1)
                self._send_in()
        elif dtype == D_LS_END and len(body) >= 4 and struct.unpack(">I", body[:4])[0] == self.sid:
            if not self.host and p.hid == self.host_hid and len(body) >= 9 and body[4] == LS_END_SWITCH and \
                    self.stop is None:
                self.stop = dict(frame=None, game=struct.unpack(">I", body[5:9])[0], t=self.L.clock())
            if self.host:
                src = self.recv.get(p.hid)
                if src is not None and src not in self.relay.dead:
                    self.relay.dead.add(src)
                    self.seat_left(src, "left (%s)" % p.label())
                    self._emit()
            elif p.hid == self.host_hid and not self.solo:
                if self.stop is not None:
                    self.on_release("the host switches the game", tell=False)
                elif self.rcfg is not None and self.rcfg["sid"] == self.sid:
                    self.back_to_room()
                    self.on_release("the host ended the room's game", tell=False)     # back to the room
                else:
                    self._go_solo("the host ended the session")

    def _stalls_of(self, s):
        """Its hook's stall count (16-bit, as reported), or None: ours from the feed, a seat's from its last D_LS_IN."""
        if s == self.src and self.feed is not None:
            return self.feed.aux["stalls"]
        st = self.stats.get(s)
        return None if st is None else st["stalls"]

    def _stall_share(self, s, frame):
        """Share of the last LS_LOWER_RUNS frames on which this console's hook stalled, or None (not yet known)."""
        return self._share(self.stall_hist, s, frame, self._stalls_of(s))

    def _last_share(self, s, frame):
        """Share of the last LS_LOWER_RUNS frames the host waited on this console's pad (the last one in), or None."""
        last = self.relay.last
        return self._share(self.last_hist, s, frame, last[s] if s < len(last) else None)

    def _share(self, hist, s, frame, n):
        """Share of the last LS_LOWER_RUNS frames a count (16-bit) rose on, from its history in hist, or None."""
        if n is None:
            return None
        h = hist.setdefault(s, collections.deque())
        if not h or h[-1][0] != frame:
            h.append((frame, n))
        while len(h) > 1 and h[1][0] <= frame - LS_LOWER_RUNS:
            h.popleft()
        f0, n0 = h[0]
        if frame - f0 < LS_LOWER_RUNS * 0.9:
            return None
        return ((n - n0) & 0xFFFF) / float(frame - f0)

    def _adapt_delay(self):
        """Host: the input delay every console needs. Raised to the largest new ask (a console waited: its round trip
        in frames and a margin), within what every console's hook holds; put back after a lowering that a console
        then waited on; lowered when every console's hook held more bundles than it needed for LS_LOWER_RUNS runs.
        Every change is made in the bundles, so every console makes it at the same frame."""
        r = self.relay
        if r.replay is not None:
            return                      # the recording carries the delay it played with
        if self.game_fixed is not None:
            return self._hold_game_delay()
        now = self.L.clock()
        mode = self.delay_mode()
        if mode != self.dmode:
            log.info("lockstep %08X: input delay mode %s -> %s at frame %d", self.sid, DELAY_MODES[self.dmode],
                     DELAY_MODES[mode], r.next)
            self.dmode = mode
            if mode != DM_FIXED:
                self.fixed = None
        r.breaks = LS_BREAK_RUNS if mode == DM_BREAKS else 0
        if mode == DM_FIXED and self.fixed is None and self.t_first is not None and \
                now - self.t_first >= LS_FIX_MAX_S:
            self._fix(now)
        consoles, links = self._console_links()
        if consoles is None:
            return
        if self.fixed is not None:
            for s in consoles:
                self.asked[s] = links[s]["waits"]   # a wait while frozen asks for nothing, now or later
            return
        cap = min(links[s]["queue"] for s in consoles) - 2
        fresh = [s for s in consoles if links[s]["waits"] is None or links[s]["waits"] != self.asked.get(s)]
        for s in fresh:
            self.asked[s] = links[s]["waits"]
        have = r.delay_now()
        # a console faster than the session (stalls past LS_PACE_STALLS beside one that stalls no more than that, which
        # sets the pace) does not move the delay; when no console is that steady (the line is late for all), every
        # one counts. A faster console's stalls are its clock's and its pads come in early; when the host waits on a
        # console's pad (the last one in) on LS_PACE_LAST of the runs it stalls on or more, its stalls are its own
        # line's (a delay under its loop), whatever their share, and its waits, ask and LEAD must move the delay (#20:
        # a 106 ms line stalled past 2% at 7 frames, was counted faster, and the delay stayed at its ask less the
        # margin). Its own stalls are the measure: a fixed share of runs would sit between LS_PACE_STALLS and a line
        # that stalls, and is last in, on 3% of them (#34). One counted faster stays so up to LS_PACE_LAST_KEEP of its
        # stalls, so its loop's tail does not flip it to setting the pace (+ the margin) and back
        share = {s: self._stall_share(s, r.next) for s in consoles}
        last = {s: self._last_share(s, r.next) for s in consoles}
        pace = [s for s in consoles if share[s] is not None and share[s] <= LS_PACE_STALLS]
        was = [s for s in consoles if self.paced is not None and s not in self.paced]
        fast = [s for s in consoles if pace and share[s] is not None and share[s] > LS_PACE_STALLS and
                (last[s] is None or last[s] < (LS_PACE_LAST_KEEP if s in was else LS_PACE_LAST) * share[s])]
        judged = [s for s in consoles if s not in fast]
        if judged != self.paced:
            self.paced = judged
            if fast and pace:
                log.info("lockstep %08X: the pace is set by %s; %s stalled on %s of the last %d runs (faster than the "
                         "session): its waits and LEAD do not move the delay", self.sid,
                         ", ".join(self._src_name(s) for s in pace), ", ".join(self._src_name(s) for s in fast),
                         ", ".join("%.0f%%" % (100 * share[s]) for s in fast), LS_LOWER_RUNS)
        # a faster console's waits are mostly the rate's; its round trip still delays its pads, so it asks for that
        # without the margin (its need less LS_DELAY_MARGIN), and that is also its floor under any lowering. Every
        # other console's whole ask (its loop's LS_LOOP_Q x frames/s + the margin) is its floor: LEAD's fewest held
        # over a quiet window never takes the delay below the loop the console measured, until LS_FLOOR_RUNS after
        # the wait that measured it (a slow spell's ask lapses, and LEAD brings the delay down)
        quick = [s for s in fresh if s not in judged]
        fresh = [s for s in fresh if s in judged]
        for s in consoles:              # each console's highest ask over the last window: the floor does not
            h = self.need_hist.setdefault(s, collections.deque())     # follow a round trip that wobbles by one
            if links[s]["need"] and r.next - links[s]["wait_run"] < LS_FLOOR_RUNS:
                h.append((r.next, links[s]["need"]))
            while h and h[0][0] < r.next - LS_LOWER_RUNS:
                h.popleft()
        floor = max([LS_DELAY_MIN] + [max(n for _, n in self.need_hist[s]) - LS_DELAY_MARGIN * (s not in judged)
                                     for s in consoles if self.need_hist[s]])
        # a wait that spans a load asks for nothing (LsFeed._waited); no session-rate gate here, it would block a
        # needed raise
        asking = fresh
        want = min(max([links[s]["need"] for s in asking] +
                       [links[s]["need"] - LS_DELAY_MARGIN for s in quick if asking is fresh] or [0]), cap)
        asks = lambda: ", ".join("%s %d" % (self._src_name(s), links[s]["need"]) for s in consoles)
        if self.lowered and r.next - self.lowered[0] >= LS_LOWER_RUNS and not any(
                links[s]["waits"] is not None and links[s]["wait_run"] >= self.lowered[0] for s in fresh):
            self.lowered = None         # a whole window with no wait after it: the lowering held (a later wait asks
            self.backoff = LS_LOWER_BACKOFF_S[0]    # for its own need, not this lowering back)
        if self.lowered and any(links[s]["waits"] is not None and links[s]["wait_run"] >= self.lowered[0]
                                for s in fresh):
            want = max(want, min(have + self.lowered[1], cap))
            self.lower_after, self.backoff = now + self.backoff, min(self.backoff * 2, LS_LOWER_BACKOFF_S[1])
            self.lowered = None
        if want > have:
            r.add_delay(want - have)
            log.info("lockstep %08X: input delay %d -> %d frames at frame %d (asks: %s)", self.sid, have, want, r.next,
                     asks())
            return
        if r.repeat or r.lower or now < self.lower_after:
            return
        held = [links[s]["held"] for s in judged]
        if any(h is None for h in held) or any(links[s]["held_from"] < r.changed + LS_QUEUE2 for s in judged):
            return
        k = min(min(held) - 1 - LS_LOWER_SPARE, have - floor)
        if k <= 0 and mode == DM_FIXED and now - self.t_first >= LS_FIX_MIN_S:
            self._fix(now)              # a whole window since the last change left nothing to take
        elif k > 0:
            if self.lowered:            # the last lowering was never put back
                self.backoff = LS_LOWER_BACKOFF_S[0]
            r.add_delay(-k)
            self.lowered = (r.next, k)
            r.changed = r.next
            log.info("lockstep %08X: input delay %d -> %d frames from frame %d (fewest bundles held over %d runs: %s)",
                     self.sid, have, have - k, r.next, LS_LOWER_RUNS,
                     ", ".join("%s %s" % (self._src_name(s), links[s]["held"]) for s in judged))

    def _console_links(self):
        """(consoles a port plays, source -> its link), or (None, links) while one of them has not reported."""
        r, f = self.relay, self.feed
        links = dict(self.links_of)
        if f and self.src is not None:
            links[self.src] = f.link()
        # only consoles a port plays: a watcher never delays or affects the players (its asks, waits, LEAD and hook
        # queue move nothing; if it cannot keep up it waits on its own)
        played = set(r._played())
        consoles = [s for s in r.consoles if isinstance(s, int) and s not in r.dead and s in played]
        if not consoles or any(s not in links for s in consoles):
            return None, links
        return consoles, links

    def _hold_game_delay(self):
        """Host: the game's own delay from frame 0, whatever the room's mode. Only a hook queue too short for it lowers
        it, once: when every played console says its queue, or LS_FIX_MIN_S in (an A5 hook never says)."""
        r = self.relay
        consoles, links = self._console_links()
        if not self.game_capped and consoles is not None and (
                all(links[s]["queue"] >= LS_QUEUE2 for s in consoles) or
                self.t_first is not None and self.L.clock() - self.t_first >= LS_FIX_MIN_S):
            self.game_capped = True
            cap = min(links[s]["queue"] for s in consoles) - 2
            if self.game_fixed > cap:
                log.warning("lockstep %08X: the game's input delay %d is past what a hook's queue holds (%s): "
                            "%d from frame %d", self.sid, self.game_fixed, ", ".join(
                                "%s %d" % (self._src_name(s), links[s]["queue"]) for s in consoles), cap, r.next)
                self.game_fixed = cap
        have = r.delay_now()
        if have != self.game_fixed:
            r.add_delay(self.game_fixed - have)
            log.info("lockstep %08X: input delay %d -> %d frames at frame %d (the game's own)", self.sid, have,
                     self.game_fixed, r.next)

    def _fix(self, now):
        self.fixed = self.relay.delay_now()
        log.info("lockstep %08X: input delay fixed at %d frames from frame %d (measured %.1f s)", self.sid, self.fixed,
                 self.relay.next, now - self.t_first)

    def _report_health(self, now):
        """Host: each seat's lateness and holds over the last window, and its Saturn's own counts, to every seat."""
        r = self.relay
        self.next_health = now + LS_HEALTH_S
        t0, f0 = self.health_mark or (self.t0, 0)
        fps = (r.next - f0) / max(now - t0, 1e-6)
        self.health_mark = (now, r.next)
        rows = []
        for s, (late, held) in enumerate(r.window()):
            st = self.stats.get(r.ports[s])
            rows.append(dict(late=late, held=held, gone=self.seat_gone(s),
                             stalls=st["stalls"] if st else None, drops=st["drops"] if st else None,
                             rx_bad=st["rx_bad"] if st else None))
        delay = r.delay + r.shift      # in play now: a change waiting for a break is not yet
        self.health = dict(t=now, frame=r.next, fps=fps, rows=rows, delay=delay)
        u = lambda v: LS_UNKNOWN if v is None else min(int(round(v)), LS_UNKNOWN - 1)
        body = struct.pack(">IIHBB", self.sid, r.next, u(fps * 10), min(delay, 255), len(rows)) + b"".join(
            struct.pack(">HHHHHB", u(x["late"]), u(x["held"]), u(x["stalls"]), u(x["drops"]), u(x["rx_bad"]),
                        int(x["gone"])) for x in rows)
        for hid in self.recv:
            p = self.L.peers.get(hid)
            if p and p.sess:
                self.L._send(D_LS_HEALTH, body, p)
        self._send_map()

    def _on_health(self, p, body):
        if self.host or p.hid != self.host_hid or len(body) < 12:
            return
        sid, frame, fps10, delay, n = struct.unpack(">IIHBB", body[:12])
        if sid != self.sid or len(body) < 12 + 11 * n:
            return
        k = lambda v: None if v == LS_UNKNOWN else v
        rows = []
        for i in range(n):
            late, held, stalls, drops, rx_bad, fl = struct.unpack(">HHHHHB", body[12 + 11 * i:23 + 11 * i])
            rows.append(dict(late=k(late), held=k(held), gone=bool(fl & 1), stalls=k(stalls), drops=k(drops),
                             rx_bad=k(rx_bad)))
        self.health = dict(t=self.L.clock(), frame=frame, fps=None if fps10 == LS_UNKNOWN else fps10 / 10.0, rows=rows,
                           delay=delay)

    # -- live seating: which console's pad each port plays --

    def seat_ports(self, hids):
        """Host: the ports play these helpers' pads from the next frame bundled (None, or a helper not in the session:
        an idle pad; a port unplugged at the start stays so). Returns that frame, or None when nothing changes."""
        r = self.relay
        if r is None:
            return None
        f = r.remap([self.srcs.index(h) if h is not None and h in self.srcs else None for h in hids])
        if f is None:
            return None
        log.info("lockstep %08X: ports from frame %d: %s", self.sid, f, ", ".join(
            "P%d %s" % (p + 1, "-" if s is None else self._src_name(s)) for p, s in enumerate(r.ports) if p not in r.absent))
        for _ in range(3):
            self._send_map()
        self._emit()
        return f

    def _send_map(self):
        r = self.relay
        body = struct.pack(">IIB", self.sid, r.map_from, r.seats) + bytes(0xFF if s is None else s for s in r.ports)
        for hid in self.recv:
            p = self.L.peers.get(hid)
            if p and p.sess:
                self.L._send(D_LS_MAP, body, p)

    def _on_map(self, p, body):
        if self.host or p.hid != self.host_hid or len(body) < 9:
            return
        sid, frame, n = struct.unpack(">IIB", body[:9])
        if sid != self.sid or n != self.seats or len(body) < 9 + n:
            return
        ports = [None if s == 0xFF else s for s in body[9:9 + n]]
        if ports != self.ports:
            log.info("lockstep %08X: the host's ports from frame %d: %s", self.sid, frame,
                     " ".join("-" if s is None else str(s) for s in ports))
            self.ports = ports

    def _on_seat(self, p, body):
        """The room's host (not in the game, or not its lockstep host) asks us to seat these helpers."""
        if not self.host or len(body) < 5:
            return
        sid, n = struct.unpack(">IB", body[:5])
        r = self.L.rooms.room()
        if sid != self.sid or len(body) < 5 + 8 * n or r is None or r.host != p.hid or not r.start or \
                r.start["sid"] != sid:
            return
        hids, _ = _hids(body, 5, n)
        self.seat_ports([None if h == NO_HID else h for h in hids])

    def _go_solo(self, why):
        log.info("lockstep %08X: %s; our Saturn plays on with its own pad alone", self.sid, why)
        self.solo = True
        self._solo()
        self.pump()

    # -- timers --

    def _try_start_room(self, now):
        """The room's lockstep host: start once every console it started is in that game's switchboard, or when the
        room's host says to go without the rest (an empty or missing seat plays as an idle pad)."""
        c, L = self.rcfg, self.L
        if self.sid is not None or c["lshost"] != L.hid or now < self.next_start:
            return
        if now - c["t"] >= START_EXPIRE_S + ROOM_LOST_S:
            log.info("lockstep: room session %08X lapsed before it started", c["sid"])
            self.rcfg = None
            return
        if not (L.present and L.local["where"] == W_SWITCHBOARD and L.local["game"] == c["game"]) or L.save_due:
            return
        ready, waiting = {}, []
        srcs = c["plays"] + list(c["watchers"])
        for i, h in enumerate(srcs):
            if h is None or h == L.hid:
                continue
            p = L.peers.get(h)
            if p is not None and p.state == "linked" and p.sess and p.where == W_SWITCHBOARD and p.game == c["game"]:
                ready[h] = i
            else:
                waiting.append(h)
        if waiting and not c.get("go"):
            return
        if waiting:
            log.info("lockstep: room session %08X starts without %s (not on the disc)", c["sid"],
                     ", ".join(L.rooms.name_of(h) for h in waiting))
        r = L.rooms.room()
        fixed = game_fixed_delay(r.title if r is not None and r.game == c["game"] else "", c["game"])
        # --sync edge: only when every console's helper takes it and every seat is there (an empty seat never
        # decides a pad); else the host bundles, as ever
        edge = L.sync == "edge" and not waiting and all(h is not None for h in c["plays"]) and \
            all(bool(L.peers[h].xflags & X_EDGE) for h in ready)
        if L.sync == "edge" and not edge:             # say why
            why = []
            if waiting:
                why.append("not on the disc: " + ", ".join(L.rooms.name_of(h) for h in waiting))
            empty = [str(i + 1) for i, h in enumerate(c["plays"]) if h is None]
            if empty:
                why.append("empty seat " + ", ".join(empty))
            plain = [L.rooms.name_of(h) for h in ready if not L.peers[h].xflags & X_EDGE]
            if plain:
                why.append("no --sync edge on " + ", ".join(plain))
            log.info("lockstep: room session %08X --sync edge off (%s): the host bundles", c["sid"], "; ".join(why))
        self._begin(c["sid"], c["game"], len(c["plays"]), c["delay"], self.my_src(), L.hid, c["pad"], srcs,
                    edge=edge, host_seat=self.my_src())
        self.recv = ready
        if fixed is not None:
            self.game_fixed = fixed
            log.info("lockstep %08X: this game plays at input delay %d from its first frame, whatever the room's "
                     "mode", self.sid, fixed)
        for i, h in enumerate(srcs):
            if h is None or (h != L.hid and h not in ready):
                self.relay.dead.add(i)
                if i < len(c["plays"]):
                    self.relay.absent.add(i)
        self._emit()

    def _try_start(self, now):
        if self.rcfg:
            return self._try_start_room(now)
        cfg = self.cfg
        if self.sid is not None or not cfg or self.my_seat() != 0 or now < self.next_start:
            return
        L = self.L
        if not (L.present and L.local["where"] == W_SWITCHBOARD and L.local["game"] == cfg["game"]) or L.save_due:
            return
        peers = {}
        plain = []
        for i, name in enumerate(cfg["seats"][1:], 1):
            p = self._peer(name)
            if p is None or p.where != W_SWITCHBOARD or p.game != cfg["game"]:
                return
            peers[i] = p.hid
            if not p.xflags & X_EDGE:
                plain.append(name)
        edge = L.sync == "edge" and not plain
        if L.sync == "edge" and plain:          # say why, once, at the start, as a room start does
            log.info("lockstep: --sync edge off (no --sync edge on %s): the host bundles", ", ".join(plain))
        self._begin(struct.unpack(">I", os.urandom(4))[0] | 1, cfg["game"], len(cfg["seats"]), cfg["delay"], 0, L.hid,
                    cfg["pad"], cfg["seats"], edge=edge)
        self.recv = {h: i for i, h in peers.items()}
        if cfg["pin"]:                  # a bench's delay, never moved (as a room's game with its own)
            self.game_fixed = cfg["delay"]
            log.info("lockstep %08X: the session file pins the input delay at %d", self.sid, cfg["delay"])
        self._emit()

    def tick(self):
        now = self.L.clock()
        if self.last_tick is not None and now - self.last_tick >= LS_HELD_UP_S and self.sid is not None:
            log.info("lockstep %08X: this helper was held up %.1f s: no silence is counted over it", self.sid,
                     now - self.last_tick)
            if self.feed is not None:
                self.feed.last_rx = max(self.feed.last_rx, now)
            if self.relay is not None:
                self.relay.heard = [max(t, now) for t in self.relay.heard]
        self.last_tick = now
        if now >= self.next_check:
            self.next_check = now + 2.0
            self.reload()
            self._read_hold()
        self._try_start(now)
        if self.sid is None:
            return
        # After the boot retry the console reloads or is reset and calls back: wait as long as the host's no-show rule.
        # Its save's transfer over the modem is not counted (#20): the wait is from its last save frame, within a bound.
        since, limit = (max(self.t0, self.L.save_t), LS_PENDING_S) if self.boot_retry is None else \
            (self.boot_retry, self.no_show_s())
        if self.pending and now - since >= limit:
            self.end("our Saturn did not take the START in %.0f s" % limit)
            return
        if self.pending and self.boot_retry is None and now - self.t0 >= LS_SAVE_START_S:
            self.end("our Saturn did not take the START in %.0f s of save transfers" % LS_SAVE_START_S)
            return
        self.on_release()
        if self.sid is None:
            return
        self._boot_check(now)
        if self.host:
            if now >= self.next_start:
                self.next_start = now + LS_START_S
                body = struct.pack(">IIBB", self.sid, self.game, self.seats, self.delay)
                for hid, seat in self.recv.items():
                    p = self.L.peers.get(hid)
                    if hid not in self.acked and p and p.sess:
                        wb = self.width | (0x80 if self.edge is not None else 0)     # 0x80: --sync edge
                        self.L._send(D_LS_START, body + bytes([seat, wb]) + self.save_start(), p)
                        self._send_save(p)
            if self.edge is not None:
                self._edge_tick(now)
                self._window_report(now)
                if self.stop is not None:
                    self._stop_tick(now)
                    if self.sid is None:
                        return
                if self._saturn_quiet(now):
                    self._host_quiet_end(now)
                return
            if now >= self.next_send:
                self.next_send = now + LS_RESEND_S
                for hid in self.recv:
                    self._send_bundles(hid, self.have.get(hid, 0))
            for src in self.relay.check_lost(self.src):
                self.seat_left(src, "its helper silent %.0f s" % LS_LOST_S)
            spared = set(self.relay.spared)
            for src in self.relay.check_no_show(self.src):
                self.seat_left(src, "no pad for its first run and no sign of its console in %.0f s" %
                               self.relay.no_show, ("%s didn't load - playing on without them",
                                                    "%s didn't load: playing on"))
            for src in sorted(self.relay.spared - spared):
                log.info("lockstep %08X: %s has no first run %.0f s in, but its console showed life %.0f s ago: still "
                         "booting, waited for", self.sid, self._src_name(src), now - self.relay.t_start,
                         now - self.relay.alive[src])
            self._adapt_delay()
            self._emit()
            if now >= self.next_health:
                self._report_health(now)
            if self.stop is not None:
                self._stop_tick(now)
                if self.sid is None:
                    return
            if self._saturn_quiet(now):
                self._host_quiet_end(now)
                return
        else:
            if self.edge is not None:
                self._edge_tick(now)
                self._window_report(now)
                if self._saturn_quiet(now):
                    self._seat_quiet_end(now)
                    return
                if self.stop is not None and now >= self.next_send:
                    self._send_in()     # our Saturn's run, which the host's stop waits on (edge sends no D_LS_IN else)
                host = self.L.peers.get(self.host_hid)
                if self.active and (host is None or host.state != "linked"):
                    # edge has no solo play: our console leaves for the room (its hook resets it), never left waiting
                    log.info("lockstep %08X: the host's helper is lost; our Saturn leaves the game", self.sid)
                    self.stop = dict(frame=None, game=LOBBY_PICK, t=now, own=True)
                    self.end("the host's helper is lost")
                return
            if not self.solo and self._saturn_quiet(now):
                self._seat_quiet_end(now)
                return
            if not self.solo and now >= self.next_send:
                self._send_in()
            host = self.L.peers.get(self.host_hid)
            if self.active and not self.solo and (host is None or host.state != "linked"):
                self._go_solo("the host's helper is lost")
        if self.active and self.feed.v2:
            self.pump()                 # an A6 hook's budget refills by time
        self._window_report(now)

    def _window_report(self, now):
        """Every LS_REPORT_S: frames/s, the Saturn link's bytes and the summary (its stalls), host and seats, edge or
        not (edge's frame: our console's run, its relay is not fed)."""
        if self.active and now >= self.next_report:
            self.next_report = now + LS_REPORT_S
            f, (t, up, down, fr) = self.feed, self.mark
            frame = f.run if self.edge is not None else self.relay.next if self.relay else self.host_next
            dt = max(now - t, 1e-6)
            log.info("lockstep %08X: %.0f frames/s, Saturn link %.0f B/s up %.0f B/s down; %s", self.sid,
                     (frame - fr) / dt, (f.up_bytes - up) / dt, (f.down_bytes - down) / dt, self.summary())
            self.mark = (now, f.up_bytes, f.down_bytes, frame)

    def _host_quiet_end(self, now):
        f = self.feed
        log.info("lockstep %08X: our Saturn silent %.1f s at run %d (reset?); the game ends for every seat",
                 self.sid, now - f.last_rx, f.run)      # the host's console is gone: the seats go back to the room
        self.stop = dict(frame=None, game=LOBBY_PICK, t=now, done=None, sent=0.0)
        self.end("our Saturn went quiet", over=False)
        self.L.set_local(where=W_AWAY, partner=NO_HID)
        self.L.drop_line("our Saturn was reset: its line is free for its next call")

    def _seat_quiet_end(self, now):
        f = self.feed
        log.info("lockstep %08X: our Saturn silent %.1f s at run %d (reset?); we leave the game", self.sid,
                 now - f.last_rx, f.run)
        self.end("our Saturn went quiet", over=False)
        self.L.set_local(where=W_AWAY, partner=NO_HID)
        self.L.drop_line("our Saturn was reset: its line is free for its next call")

    def _saturn_quiet(self, now):
        """Our Saturn (its hook keeps alive) silent LS_QUIET_S, or LS_QUIET_WAIT_S while it waits for a bundle; what came
        while this process was held up is read first, since it is no silence."""
        f = self.feed
        quiet = lambda: self.active and f.keepalive and now - f.last_rx >= (LS_QUIET_WAIT_S if f.stalled else LS_QUIET_S)
        if quiet():
            self.L.drain_saturn()
        return quiet()

    def next_due(self):
        if self.sid is None:
            return None
        f = self.feed
        if self.active and f and f.v2 and f.sent < f.have:
            return f.wake_in(self.L.clock())
        return LS_RESEND_S


# -- rooms: a host, a game picked in the room, and seats; the host's helper holds the room (notes/design.md) --

def _room_game(title, game=0):
    key = ROOM_GAME_IDS.get(game)
    if key:
        return next(g for g in ROOM_GAMES if g[0] == key)
    t = (title or "").upper()
    return next((g for g in ROOM_GAMES if g[0] in t and g[0] not in ROOM_ID_ONLY), None)


def game_seats(title, game=0):
    """(seats, kind, bytes per pad, lockstep delay) for a game, by its match id, else by its title."""
    g = _room_game(title, game)
    if g is None:
        return 2, K_RELAY, 1, 0
    key, seats, kind, pad, delay = g
    return seats, kind, pad, ROOM_FIXED_DELAY.get(key, delay)


def game_fixed_delay(title, game=0):
    """The input delay this game always plays at, or None: the room's delay mode decides."""
    g = _room_game(title, game)
    return ROOM_FIXED_DELAY.get(g[0]) if g else None


def game_no_show_s(title, game=0):
    """How long the host waits for a seat's first run in this game before it plays as an idle pad."""
    g = _room_game(title, game)
    return ROOM_NO_SHOW_S.get(g[0], LS_NO_SHOW_S) if g else LS_NO_SHOW_S


class DiscCheck:
    """A room start's seats' disc ids (D_DISC, our Saturn's HELLO): one line per seat once its ids are known, and a
    WARNING when two seats' game files differ. It only logs; nothing waits on it."""

    def __init__(self, links):
        self.L = links
        self.cur = None

    def begin(self, rid, stamp, game, title, seats):
        """seats: [(label, helper id)] of everyone the start runs the game on."""
        self.end()
        self.cur = dict(head="room %08X start %d %08X %s" % (rid, stamp, game, title), game=game, seats=seats,
                        t=self.L.clock(), said={}, differ=None)
        self.check()

    def _name(self, hid):
        if hid == self.L.hid:
            return self.L.local["name"] or "us"
        p = self.L.peers.get(hid)
        return p.name if p and p.name else hid.hex()[:8]

    def ids(self, hid, game):
        """((files, whole), how) for a seat on game, ids (0, 0) when its disc has none; None: not heard yet."""
        d = self.L.disc if hid == self.L.hid else getattr(self.L.peers.get(hid), "disc", None)
        if d is None or d[0] != game:
            return None
        _, sat, here = d
        if sat[0]:
            how = "its Saturn's" + ("" if not here[0] else ", the disc file agrees" if here == sat else
                                    "; the disc file here is disc %08X build %08X" % here)
            return sat, how
        if here[0]:
            return here, "the disc file's; its Saturn sent none (an older disc)"
        return (0, 0), "its disc predates disc ids"

    def check(self):
        c = self.cur
        if c is None:
            return
        for label, hid in c["seats"]:
            if hid in c["said"]:
                continue
            got = self.ids(hid, c["game"])
            if got is None:
                continue
            c["said"][hid] = got[0]
            log.info("%s: %s %s: %s (%s)", c["head"], label, self._name(hid),
                     "disc %08X build %08X" % got[0] if got[0][0] else "disc unknown", got[1])
        known = [(label, hid, c["said"][hid]) for label, hid in c["seats"] if c["said"].get(hid, (0,))[0]]
        files, wholes = {v[0] for _, _, v in known}, {v[1] for _, _, v in known}
        key = (frozenset(files), frozenset(wholes))
        if len(wholes) < 2 or key == c["differ"]:
            return
        c["differ"] = key
        rows = ", ".join("%s %s disc %08X build %08X" % (label, self._name(hid), v[0], v[1]) for label, hid, v in known)
        if len(files) > 1:
            log.warning("%s: DISCS DIFFER: %s: not the same game files (hook, library or IP); play goes on",
                        c["head"], rows)
        else:
            log.info("%s: same game files, switchboard builds differ (another front or version): %s", c["head"], rows)

    def _unheard(self, why):
        c = self.cur
        for label, hid in c["seats"]:
            if hid not in c["said"]:
                p = self.L.peers.get(hid)
                log.info("%s: %s %s: disc not reported %s (%s)", c["head"], label, self._name(hid), why,
                         "its helper predates disc ids" if hid != self.L.hid and (p is None or p.disc is None) else
                         "its Saturn did not say HELLO from this game")

    def tick(self, now):
        if self.cur is not None and now - self.cur["t"] >= DISC_WAIT_S:
            self._unheard("in %.0f s" % DISC_WAIT_S)
            self.cur = None

    def end(self):
        if self.cur is not None and self.cur["said"]:
            self._unheard("before the start ended")
        self.cur = None


class Room:
    """One room as its host last sent it. seats[i] is (helper id, pad on that console) or None."""

    def __init__(self, rid, host, now):
        self.rid, self.host, self.ver = rid, host, 0
        self.private = self.playing = self.closed = False
        self.game, self.title = 0, ""
        self.dmode = DM_ADAPTIVE
        self.seats = [None] * ROOM_SEATS_MAX
        self.members = []               # join order: the first one after the host becomes host when it leaves
        self.names, self.mflags, self.pads = {}, {}, {}
        self.invites = []
        self.requests = {}              # helper id -> the seat it asked the host for
        self.start = None               # the last start: stamp, sid, game, kind, delay, pad, lshost, plays, watchers, go
        self.stamp = 0
        self.start_t = None
        self.phase = PH_IDLE
        self.deadline = self.expires = None     # the start: when the host is asked about the missing, when it lapses
        self.over_since = None
        self.heard = now
        self.host_lost = False
        self.news = (0, "")             # (seq, text): what the host last told the room happened
        self.ended = 0                  # the start stamp the host ended by hand
        self.line = []                  # the wait line, longest waiting first: the next game's free seats go to it
        self.ready = []                 # members who said Ready for the next game; a start clears it
        self.count_end = None           # the clock time the host's Start countdown ends (None: none runs)
        self.count_n = 0                # the players that countdown's start had (Start pressed again answers it)
        self.away = set()               # host: the members whose Saturn the room was told is reconnecting

    def seat_of(self, hid):
        return next((i for i, s in enumerate(self.seats) if s and s[0] == hid), None)

    def taken(self):
        return sum(1 for s in self.seats if s)

    def detached(self, hid):
        return bool(self.mflags.get(hid, 0) & M_DETACHED)


def _hids(body, off, n):
    return [bytes(body[off + 8 * i:off + 8 * i + 8]) for i in range(n)], off + 8 * n


def _secs(t, now):
    return 0xFFFF if t is None else max(0, min(0xFFFE, int(round(t - now))))


def count_ms(r, now):
    """ms until the room's Start countdown ends: 0 when none runs, else 1..65535 (1 once it is due)."""
    if r.count_end is None:
        return 0
    return max(1, min(0xFFFF, int(math.ceil((r.count_end - now) * 1000))))


def _suffixed(name, sfx):
    return "%s-%s" % (name[:11 - len(sfx)], sfx)


def room_pack(r, now):
    """The trailer after the start (phase, seconds to the host's question and to the lapse, go, news, the delay mode,
    then the wait line): an older helper stops reading before it."""
    fl = (RF_PRIVATE if r.private else 0) | (RF_PLAYING if r.playing else 0) | (RF_CLOSED if r.closed else 0)
    b = struct.pack(">II", r.rid, r.ver) + r.host + bytes([fl]) + struct.pack(">I", r.game) + _pack_str(r.title, TITLE_MAX)
    b += bytes([len(r.seats)]) + b"".join((s[0] + bytes([s[1]])) if s else NO_HID + b"\0" for s in r.seats)
    b += bytes([len(r.members)]) + b"".join(h + bytes([r.mflags.get(h, 0), r.pads.get(h, 1)]) +
                                             _pack_str(r.names.get(h, ""), 12) for h in r.members)
    b += bytes([len(r.invites)]) + b"".join(r.invites)
    b += bytes([len(r.requests)]) + b"".join(h + bytes([s]) for h, s in r.requests.items())
    st = r.start
    cnt = count_ms(r, now)
    trailer = bytes([r.phase]) + struct.pack(">HH", _secs(r.deadline, now), _secs(r.expires, now)) + \
        bytes([int(bool(st and st.get("go")))]) + struct.pack(">BI", r.news[0] & 0xFF, r.ended) + \
        _pack_str(r.news[1], NEWS_MAX) + bytes([r.dmode]) + \
        (bytes([len(r.line)]) + b"".join(r.line) if r.line or r.ready or cnt else b"") + \
        (bytes([len(r.ready)]) + b"".join(r.ready) if r.ready or cnt else b"") + \
        (struct.pack(">H", cnt) if cnt else b"")
    if not st:
        return b + struct.pack(">I", 0) + trailer
    plays = [h or NO_HID for h in st["plays"]]
    return b + struct.pack(">IIIBBB", st["stamp"], st["sid"], st["game"], st["kind"], st["delay"], st["pad"]) + \
        st["lshost"] + bytes([len(plays)]) + b"".join(plays) + bytes([len(st["watchers"])]) + b"".join(st["watchers"]) + \
        trailer


def room_unpack(body, now):
    """A Room from a D_ROOM body, or None if it is cut short."""
    try:
        rid, ver = struct.unpack(">II", body[:8])
        r = Room(rid, bytes(body[8:16]), now)
        r.ver = ver
        fl, r.game = body[16], struct.unpack(">I", body[17:21])[0]
        r.private, r.playing, r.closed = bool(fl & RF_PRIVATE), bool(fl & RF_PLAYING), bool(fl & RF_CLOSED)
        t, off = _lenstr(body, 21, TITLE_MAX)
        if t is None:
            return None
        r.title = _ascii(t)
        n, off = body[off], off + 1
        r.seats = []
        for _ in range(n):
            h = bytes(body[off:off + 8])
            r.seats.append((h, body[off + 8]) if h != NO_HID else None)
            off += 9
        n, off = body[off], off + 1
        for _ in range(n):
            h = bytes(body[off:off + 8])
            r.members.append(h)
            r.mflags[h], r.pads[h] = body[off + 8], body[off + 9]
            nm, off = _lenstr(body, off + 10, 12)
            if nm is None:
                return None
            r.names[h] = _ascii(nm)
        n = body[off]
        r.invites, off = _hids(body, off + 1, n)
        n, off = body[off], off + 1
        for _ in range(n):
            r.requests[bytes(body[off:off + 8])] = body[off + 8]
            off += 9
        if off + 4 > len(body):
            return None
        stamp = struct.unpack(">I", body[off:off + 4])[0]
        r.stamp = stamp
        if stamp:
            _, sid, game, kind, delay, pad = struct.unpack(">IIIBBB", body[off:off + 15])
            lshost = bytes(body[off + 15:off + 23])
            plays, off = _hids(body, off + 24, body[off + 23])
            watchers, off = _hids(body, off + 1, body[off])
            if len(lshost) != 8 or off > len(body):
                return None
            r.start = dict(stamp=stamp, sid=sid, game=game, kind=kind, delay=delay, pad=pad, lshost=lshost,
                           plays=[h if h != NO_HID else None for h in plays], watchers=watchers, go=False)
        else:
            off += 4
        if off + 6 <= len(body):
            r.phase = body[off]
            dl, ex = struct.unpack(">HH", body[off + 1:off + 5])
            r.deadline, r.expires = (None if dl == 0xFFFF else now + dl), (None if ex == 0xFFFF else now + ex)
            if r.start:
                r.start["go"] = bool(body[off + 5] & 1)
            if off + 11 <= len(body):
                seq, r.ended = struct.unpack(">BI", body[off + 6:off + 11])
                t, end = _lenstr(body, off + 11, NEWS_MAX)
                r.news = (seq, _ascii(t) if t is not None else "")
                if t is not None and end < len(body) and body[end] < len(DELAY_MODES):
                    r.dmode = body[end]
                if t is not None and end + 1 < len(body):
                    line, off = _hids(body, end + 2, body[end + 1])
                    if off > len(body):
                        return None
                    r.line = line
                    if off < len(body):         # then who is ready; an older helper's body ends before it
                        ready, off = _hids(body, off + 1, body[off])
                        if off > len(body):
                            return None
                        r.ready = ready
                        if off + 2 <= len(body):    # then the Start countdown's ms
                            ms = struct.unpack(">H", body[off:off + 2])[0]
                            r.count_end = now + ms / 1000.0 if ms else None
        else:
            r.phase = PH_PLAYING if r.playing else PH_IDLE
        return r
    except (IndexError, struct.error):
        return None


class Rooms:
    """The rooms this helper knows, and the one its player is in. Every action is this helper's player's: the
    Saturn's ROOM_DO and (later) the browser companion call the same methods. Methods return (error, arg)."""

    def __init__(self, links):
        self.L = links
        self.rooms = {}                 # rid -> Room
        self.mine = None                # rid of our room
        self.handles, self.next_handle = {}, 1
        self.done = {}                  # rid -> the start stamp we acted on
        self.declined = set()           # rids whose invite we declined (until the host invites again)
        self.note = (0, 0.0)            # (code, until): the last refusal a host sent us
        self.news = (0, "", 0.0, "")    # (seq, text, until, short): what just happened in our room, for our player
        self.news_held = False          # our Saturn is going back to its menu: news waits for the menu's ROOM?
        self.mate = None                # the other seat of a relay game this room started
        self.cur = None                 # (rid, stamp, game, sid): the start we are in, until it ends here
        self.switching = None           # (rid, game): we host it and every console is leaving its game for this one
        self.next_send = 0.0
        self.asked = None               # [rid, seat, when, seen in the host's copy]: our seat request
        self.gen = Generations()
        self.on_start = lambda game: None
        self.on_unstart = lambda game: None
        self.title_of = lambda game: ""

    # -- reading --

    def room(self):
        return self.rooms.get(self.mine) if self.mine is not None else None

    def hosting(self):
        r = self.room()
        return r is not None and r.host == self.L.hid

    def name_of(self, hid, r=None):
        if hid == self.L.hid:
            return self.L.local["name"]
        p = self.L.peers.get(hid)
        if p is not None and p.name:
            return self.L.shown_name(p)
        return (r.names.get(hid, "") if r else "") or "PLAYER"

    def _linked(self, hid):
        if hid == self.L.hid:
            return True
        p = self.L.peers.get(hid)
        return p is not None and p.state == "linked" and p.sess is not None and not p.lflags & L_LEFT

    def has_game(self, hid, game):
        """False only when we know that helper's list and the game is not in it."""
        if hid == self.L.hid:
            _, listing, plain = self.L.games_source()
            return plain or any(g == game for g, _ in listing)
        p = self.L.peers.get(hid)
        if p is None:
            return False
        if p.members is None or p.lflags & L_PLAIN or p.games is None or p.games_have != p.games_gen:
            return True
        return game in p.games

    def rooms_client(self, hid):
        if hid == self.L.hid:
            return self.L.rooms_client
        p = self.L.peers.get(hid)
        return p is not None and p.ver >= ROOMS_HELPER_VERSION and bool(p.lflags & L_ROOMS)

    def handle(self, rid):
        if rid not in self.handles:
            used = set(self.handles.values())
            while self.next_handle in used or self.next_handle in (0, 0xFF):
                self.next_handle = self.next_handle % 254 + 1
            self.handles[rid] = self.next_handle
            self.next_handle = self.next_handle % 254 + 1
        return self.handles[rid]

    def by_handle(self, h):
        return next((rid for rid, x in self.handles.items() if x == h and rid in self.rooms), None)

    def listed(self):
        """Rooms to show: ours first, then the ones that invited us, then by host name."""
        rs = [r for r in self.rooms.values() if not r.closed]
        return sorted(rs, key=lambda r: (r.rid != self.mine, not self.invited(r), self.name_of(r.host, r), r.rid))

    def invited(self, r):
        return not self.L.out_of_lobby() and self.L.hid in r.invites and r.rid not in self.declined and r.rid != self.mine

    def in_room(self, hid):
        return self.room_of(hid) is not None

    def next_host(self, r):
        """Who takes the room if its host leaves: the first member after it in join order that is still linked, one
        whose Saturn is reconnecting only when nobody else is."""
        linked = [h for h in r.members if h != r.host and self._linked(h)]
        return next((h for h in linked if not self.reconnecting(h)), linked[0] if linked else None)

    def _can_play(self, h):
        """Linked and its Saturn not reconnecting: a start includes it (a reconnecting member keeps its seat)."""
        return self._linked(h) and not self.reconnecting(h)

    def room_of(self, hid):
        return next((r for r in self.rooms.values() if not r.closed and hid in r.members), None)

    # -- the host's side --

    def _nseats(self, r):
        return ROOM_SEATS_MAX

    def used(self, r):
        return min(len(r.seats), game_seats(r.title, r.game)[0]) if r.game else len(r.seats)

    def _fill(self, r):
        """Members waiting for a seat (not watching by choice) take the open ones, in join order: a member with the
        game takes one the game uses, one without it a seat past them."""
        used = self.used(r)
        for h in r.members:
            if r.seat_of(h) is None and not r.detached(h):
                free = [i for i, s in enumerate(r.seats) if s is None]
                if not free:
                    return
                plays = [i for i in free if i < used]
                out = [i for i in free if i >= used]
                owner = not r.game or self.has_game(h, r.game)
                r.seats[(plays or out)[0] if owner else (out or plays)[0]] = (h, 0)

    def _seat_owners(self, r):
        """Members with the game who sit out, into the game's seats that are open or held by a member without it,
        when there are enough of those for all of them. Returns the moves as (helper id, seat)."""
        if not r.game:
            return []
        used = self.used(r)
        has = lambda h: self.has_game(h, r.game)
        out = [h for h in r.members if has(h) and not r.detached(h) and (r.seat_of(h) is None or r.seat_of(h) >= used)]
        free = [i for i in range(used) if r.seats[i] is None or not has(r.seats[i][0])]
        if not out or len(out) > len(free):
            return []
        moves = []
        for h, seat in zip(out, free):
            old, there = r.seat_of(h), r.seats[seat]
            r.seats[seat] = (h, 0)
            if old is not None:
                r.seats[old] = there
            elif there:
                spare = next((i for i in range(used, len(r.seats)) if r.seats[i] is None), None)
                if spare is not None:
                    r.seats[spare] = there
                else:
                    r.mflags[there[0]] = r.mflags.get(there[0], 0) | M_DETACHED
            moves.append((h, seat))
        return moves

    def _tell(self, text, short=None):
        """News for our own player: text on the page, short (if given) on the Saturn's room screen."""
        seq = self.news[0] % 255 + 1
        self.news = (seq, text, float("inf") if self.news_held else self.L.clock() + NEWS_S, short or text)
        log.info("news: %s", text)

    def _say(self, r, text, me_too=True):
        """Host: news for everyone in the room (sent with it)."""
        r.news = (r.news[0] % 255 + 1, text[:NEWS_MAX])
        if me_too:
            self._tell(text)

    def game_news(self, text, short):
        """News from our game: to the whole room when we host it (short, as the wire carries), else to our player."""
        r = self.room()
        if r is not None and r.host == self.L.hid:
            self._say(r, short, me_too=False)
            self._changed(r)
        self._tell(text, short)

    def news_now(self, short=False):
        seq, text, until, brief = self.news
        return (seq, brief if short else text) if seq and self.L.clock() < until else (0, "")

    def hold_news(self):
        """Our Saturn goes back to its menu: what just happened waits for the menu's first ROOM?, then NEWS_S more."""
        seq, text, until, brief = self.news
        self.news_held = True
        if seq and self.L.clock() < until:
            self.news = (seq, text, float("inf"), brief)

    def _flags(self, r):
        now = self.L.clock()
        r.line = [h for h in r.line if h in r.members and not self._in_game_seat(r, h)]
        for h in r.members:
            f = r.mflags.get(h, 0) & M_DETACHED
            p = self.L.peers.get(h)
            f |= M_HOST if h == r.host else 0
            f |= M_NO_GAME if r.game and not self.has_game(h, r.game) else 0
            f |= M_WANTS if h in r.requests else 0
            f |= M_OLD if not self.rooms_client(h) else 0
            f |= M_LOST if h != self.L.hid and (p is None or p.state != "linked") else 0
            if r.phase in (PH_LOADING, PH_WAITING) and r.start and h in self._included(r.start):
                f |= M_LOADED if self._ready(h, r.start) else M_LOADING
            r.mflags[h] = f
            r.names[h] = self.name_of(h, r)
            r.pads.setdefault(h, 1)

    @staticmethod
    def _included(st):
        return [h for h in st["plays"] if h] + list(st["watchers"])

    def _ready(self, h, st):
        """That console is in the start's game's switchboard (or already in the session)."""
        L = self.L
        if h == L.hid:
            if L.ls is not None and L.ls.sid == st["sid"]:
                return True
            return L.present and L.local["where"] == W_SWITCHBOARD and L.local["game"] == st["game"]
        p = L.peers.get(h)
        return (p is not None and p.state == "linked" and p.sess is not None and p.where == W_SWITCHBOARD and
                p.game == st["game"])

    def _still_loading(self, h):
        """That console's helper says it is loading a disc (its Saturn said LOADING and has not said HELLO)."""
        if h == self.L.hid:
            return bool(self.L.loading)
        p = self.L.peers.get(h)
        return p is not None and p.state == "linked" and bool(p.lflags & L_LOADING)

    def missing(self, r):
        st = r.start
        return [h for h in self._included(st) if not self._ready(h, st)] if st else []

    def _live(self, r):
        """The room's game runs: its lockstep host's Saturn is in the session; a relay game: either seat plays it."""
        st, L = r.start, self.L
        if st is None:
            return False
        if st["kind"] != K_LOCKSTEP:
            for h in [x for x in st["plays"] if x]:
                if h == L.hid:
                    if L.patch is not None and L.patch.active and L.patch.game == st["game"]:
                        return True
                    continue
                p = L.peers.get(h)
                if p is not None and p.state == "linked" and p.where == W_PLAYING and p.game == st["game"]:
                    return True
            return False
        h = st["lshost"]
        if h == L.hid:
            return bool(L.ls is not None and L.ls.sid == st["sid"] and L.ls.active)
        p = L.peers.get(h)
        return p is not None and p.state == "linked" and p.where == W_PLAYING and p.game == st["game"]

    def _set_phase(self, r, phase, why):
        over = r.phase == PH_PLAYING and phase == PH_IDLE
        r.phase, r.playing = phase, phase != PH_IDLE
        if phase == PH_IDLE:
            r.deadline = r.expires = None
        log.info("room %08X: %s", r.rid, why)
        if over and r.line:
            self._rotate(r)
        return True

    def reconnecting(self, hid):
        """That member's Saturn dropped its call unexpectedly and its helper holds its seat for it to call back."""
        if hid == self.L.hid:
            return self.L.away_said()
        p = self.L.peers.get(hid)
        return p is not None and p.state == "linked" and bool(p.xflags & X_RECONNECTING)

    def _say_away(self, r):
        """Host: the room hears who is reconnecting and who is back. True when it was told something."""
        away = {h for h in r.members if self.reconnecting(h)}
        gone = [h for h in r.members if h in away and h not in r.away]
        back = [h for h in r.members if h in r.away and h not in away]
        r.away = away
        if not gone and not back:
            return False
        def line(named):
            parts = []
            for hs, verb in ((back, "back"), (gone, "reconnecting...")):
                names = [self.name_of(h, r) for h in hs]
                if len(names) == 1:
                    parts.append("%s is %s" % (names[0], verb))
                elif names:
                    who = ", ".join(names[:-1]) + " and " + names[-1] if named else "%d players" % len(names)
                    parts.append("%s are %s" % (who, verb))
            return ", ".join(parts)
        text = line(True)               # one news slot: every member that changed this tick is in the one line
        text = text if len(text) <= NEWS_MAX else line(False)
        self._say(r, text, me_too=any(h != self.L.hid for h in gone + back))
        return True

    def _in_game_seat(self, r, h):
        s = r.seat_of(h)
        return s is not None and s < self.used(r)

    def _rotate(self, r):
        """Host, a game over with someone waiting: its players go to the back of the line in seat order, then
        the game's free seats, lowest first, go to whoever has waited longest (and has the game)."""
        used = self.used(r)
        for i in range(used):
            s = r.seats[i]
            if s:
                r.seats[i] = None
                r.mflags[s[0]] = r.mflags.get(s[0], 0) | M_DETACHED
                if s[0] not in r.line:
                    r.line.append(s[0])
        for i in range(used):
            h = next((h for h in r.line if h in r.members and (not r.game or self.has_game(h, r.game))), None)
            if h is None:
                break
            if r.seats[i] is None:
                r.line.remove(h)
                self._move(r, h, i)
        self._fill(r)
        log.info("room %08X: next game %s; waiting: %s", r.rid, ", ".join(
            "P%d %s" % (i + 1, self.name_of(s[0], r)) for i, s in enumerate(r.seats[:used]) if s),
            ", ".join(self.name_of(h, r) for h in r.line) or "nobody")

    def _wait(self, r, hid, yes):
        """Host: hid joins (yes) or leaves the wait line; a member in a game seat cannot wait."""
        if yes == (hid in r.line):
            return 0
        if yes:
            if self._in_game_seat(r, hid):
                return E_SEAT
            r.line.append(hid)
        else:
            r.line.remove(hid)
        self._changed(r, "%s %s" % (self.name_of(hid, r), "waits to play" if yes else "stops waiting"))
        return 0

    def _step(self, r, now):
        """Host: the start's phase from where its consoles are. True when it changed."""
        st = r.start
        if r.phase in (PH_LOADING, PH_WAITING):
            if st is None:
                return self._set_phase(r, PH_IDLE, "no start")
            if self._live(r):
                return self._set_phase(r, PH_PLAYING, "playing %s" % r.title)
            if r.expires is not None and now >= r.expires:
                self._say(r, "The start was cancelled: not everyone loaded")
                self._cancel(r, "not everyone loaded in %.0f s" % START_EXPIRE_S, send=False)
                return True
            missing = self.missing(r)
            if r.phase == PH_LOADING and missing and not st.get("go") and r.deadline is not None and now >= r.deadline:
                slow = [h for h in missing if self._still_loading(h)]
                if slow:
                    self._say(r, "%s still loading - seat held" % ", ".join(self.name_of(h, r) for h in slow))
                return self._set_phase(r, PH_WAITING, "not loaded after %.0f s: %s; the host decides" % (
                    START_LOAD_S, ", ".join(self.name_of(h, r) for h in missing)))
        elif r.phase == PH_PLAYING:
            live = self._live(r) if st and st["kind"] == K_LOCKSTEP else (st is not None and self._still_playing(r))
            if live:
                r.over_since = None
                return False
            if r.over_since is None:
                r.over_since = now
            if now - r.over_since >= ROOM_OVER_S or (st and st["lshost"] == self.L.hid):
                self._set_phase(r, PH_IDLE, "its game is over")
                self._say(r, "The game is over - back to the room")
                if self.cur and self.cur[0] == r.rid:
                    self._unstart("the game is over")
                return True
        return False

    def _cancel(self, r, why, send=True):
        r.phase, r.playing, r.deadline, r.expires = PH_IDLE, False, None, None
        r.count_end = None
        if r.start:
            r.start["go"] = False
        if send:
            self._changed(r, "start cancelled: " + why)
        else:
            log.info("room %08X: start cancelled: %s", r.rid, why)
        if self.cur and self.cur[0] == r.rid:
            self._unstart("the start was cancelled: " + why)

    def on_session_end(self, sid, why):
        """Our lockstep session ended: in a room we host, that game is over (or its start is)."""
        r = self.room()
        if r is None or r.host != self.L.hid or not r.start or r.start["sid"] != sid:
            return
        if r.phase == PH_PLAYING:
            self._set_phase(r, PH_IDLE, "its game is over (%s)" % why)
            if not (self.switching and self.switching[0] == r.rid):
                self._say(r, "%s ended the game - back to the room" % self.name_of(self.L.hid), me_too=False)
            self._changed(r)
            if self.cur and self.cur[0] == r.rid:
                self._unstart("the game is over")
        elif r.phase in (PH_LOADING, PH_WAITING):
            self._cancel(r, why)

    def _unstart(self, why):
        """Our part in the room's start ends: no pending START, session, pick or load is left to fire later."""
        cur, self.cur = self.cur, None
        if not cur:
            return
        rid, stamp, game, sid = cur
        L = self.L
        log.info("room %08X: start %d ends here: %s", rid, stamp, why)
        L.discs.end()
        if L.ls is not None:
            if L.ls.rcfg is not None and L.ls.rcfg["sid"] == sid:
                L.ls.rcfg = None
            if L.ls.sid == sid:
                L.ls.on_release(why)
        if L.patch is not None and not L.patch.active and L.patch.game == game:
            L.end_patch(why)
        if L.want == game:
            L.want_done_t = max(L.want_t, L.want_done_t)
            L.want, L.want_until, L.want_launch = 0, None, False
            L._update_ready()
            L._info_all()
        self.mate = None
        self.on_unstart(game)

    def _sync_ls(self, st):
        """The lockstep session a start set up follows the start's changes (a member left, the host said go)."""
        ls = self.L.ls
        if st and ls is not None and ls.rcfg is not None and ls.rcfg["sid"] == st["sid"]:
            ls.rcfg.update(plays=list(st["plays"]), watchers=list(st["watchers"]), go=bool(st.get("go")))

    def _busy(self, r):
        return E_STARTING if r.phase in (PH_LOADING, PH_WAITING) else E_PLAYING if r.phase == PH_PLAYING else 0

    def _still_playing(self, r):
        st = r.start
        for h in [x for x in st["plays"] if x] + st["watchers"]:
            if h == self.L.hid:
                where, game = self.L.local["where"], self.L.local["game"]
                loading = self.L.loading
            else:
                p = self.L.peers.get(h)
                if p is None or p.state != "linked":
                    continue
                where, game, loading = p.where, p.game, bool(p.lflags & L_LOADING)
            # a game disc's switchboard that is the lobby panel is back in the lobby, not in the game
            if where == W_PLAYING or loading or (where == W_SWITCHBOARD and game == st["game"] and
                                                 not self.rooms_client(h)):
                return True
        return False

    def _changed(self, r, why=None):
        if why:
            log.info("room %08X: %s", r.rid, why)
        self._flags(r)
        r.ver += 1
        self._send_room(r)

    def _send_room(self, r, to=None):
        body = room_pack(r, self.L.clock())
        for p in ([to] if to else self.L.peers.values()):
            if p.state == "linked" and p.sess and p.ver >= ROOMS_HELPER_VERSION:
                self.L._send(D_ROOM, body, p)
        self.next_send = self.L.clock() + ROOM_S

    def _add(self, r, hid, watch=False):
        if hid not in r.members:
            r.members.append(hid)
        r.names[hid] = self.name_of(hid, r)
        r.mflags[hid] = M_DETACHED if watch else 0
        r.pads[hid] = 1
        if hid in r.invites:
            r.invites.remove(hid)
        self._fill(r)

    def _remove(self, r, hid, why, news=None):
        if hid not in r.members:
            return
        gone = self.name_of(hid, r)
        r.members.remove(hid)
        if hid in r.ready:
            r.ready.remove(hid)
        r.seats = [s if not s or s[0] != hid else None for s in r.seats]
        r.requests.pop(hid, None)
        r.mflags.pop(hid, None)
        if r.start and r.phase in (PH_LOADING, PH_WAITING):
            if hid == r.host:
                self._cancel(r, "the host left", send=False)
            else:
                r.start["plays"] = [h if h != hid else None for h in r.start["plays"]]
                r.start["watchers"] = [h for h in r.start["watchers"] if h != hid]
                self._sync_ls(r.start)
        if hid == r.host:
            r.count_end = None          # the host's countdown goes with it: the new host starts again
            if r.members:
                r.host = self.next_host(r) or r.members[0]
                why += "; %s is the host now" % self.name_of(r.host, r)
                self._say(r, news or "%s left - %s is host now" % (gone, self.name_of(r.host, r)), me_too=False)
            else:
                r.closed = True
        else:
            self._say(r, news or "%s left the room" % gone)
        self._fill(r)
        self._changed(r, why)
        if r.closed:
            for _ in range(2):
                self._send_room(r)
            self.rooms.pop(r.rid, None)

    def _move(self, r, hid, seat):
        """Host: put hid in seat (swapping with whoever is there), or make it watch (seat None)."""
        old = r.seat_of(hid)
        if seat is None:
            if old is not None:
                r.seats[old] = None
            r.mflags[hid] = r.mflags.get(hid, 0) | M_DETACHED
            self._fill(r)
            return
        there = r.seats[seat]
        r.seats[seat] = (hid, 0)
        r.mflags[hid] = r.mflags.get(hid, 0) & ~M_DETACHED
        if old is not None and old != seat:
            r.seats[old] = there
        elif there and there[0] != hid:
            r.mflags[there[0]] = r.mflags.get(there[0], 0) | M_DETACHED

    def _live_ports(self, r):
        """While the room's lockstep game plays: (its start, the ports it has, the ports with no pad plugged in, the
        members whose consoles run it)."""
        st = r.start
        if r.phase != PH_PLAYING or not st or st["kind"] != K_LOCKSTEP:
            return None
        ls = self.L.ls
        if ls is not None and ls.sid == st["sid"] and ls.relay is not None:
            off = set(ls.relay.absent)
            ingame = {h for i, h in enumerate(ls.srcs) if h and i not in ls.relay.dead}
        else:
            off = {i for i, h in enumerate(st["plays"]) if h is None}
            ingame = set(self._included(st))
        return st, len(st["plays"]), off, ingame

    def _port_hids(self, r, n, off):
        return [r.seats[p][0] if p < len(r.seats) and r.seats[p] and p not in off else None for p in range(n)]

    def _move_live(self, r, hid, seat, live):
        """Host, while the room's lockstep game plays: the move (or swap, or watch) and the ports it changes, which
        every console's game takes at the same frame."""
        st, n, off, ingame = live
        if seat is not None and seat < n and seat in off:
            return E_PORT_OFF, 0
        saved = (list(r.seats), dict(r.mflags))
        before = self._port_hids(r, n, off)
        self._move(r, hid, seat)
        after = self._port_hids(r, n, off)
        if any(h is not None and h not in ingame and h != before[p] for p, h in enumerate(after)):
            r.seats, r.mflags = saved
            return E_NOT_IN_GAME, 0
        r.requests.pop(hid, None)
        moves = []
        for h in set(x for x in before + after if x):
            a, b = (after.index(h) if h in after else None), (before.index(h) if h in before else None)
            if a != b:
                moves.append((n if a is None else a, "%s %s" % (self.name_of(h, r), "out" if a is None else "to P%d" % (a + 1))))
        if moves:
            self._send_ports(st, after)
            self._say(r, "Now: " + ", ".join(t for _, t in sorted(moves)))
        self._changed(r, "live: %s %s" % (self.name_of(hid, r), "to P%d" % (seat + 1) if seat is not None else "watches"))
        return 0, 0

    def _send_ports(self, st, hids):
        L = self.L
        if st["lshost"] == L.hid:
            if L.ls is not None and L.ls.sid == st["sid"]:
                L.ls.seat_ports(hids)
            return
        p = L.peers.get(st["lshost"])
        if p is not None and p.sess:
            body = struct.pack(">IB", st["sid"], len(hids)) + b"".join(h or NO_HID for h in hids)
            for _ in range(3):
                L._send(D_LS_SEAT, body, p)

    def _set_seats(self, r, n):
        if n < len(r.seats):
            r.seats = r.seats[:n]
        else:
            r.seats += [None] * (n - len(r.seats))
        self._fill(r)

    def _on_req(self, p, body):
        if len(body) < 6:
            return
        rid, op, a = struct.unpack(">IBB", body[:6])
        r = self.rooms.get(rid)
        if r is None or r.host != self.L.hid or r.closed:
            if op != RQ_LEAVE:
                self._no(p, rid, op, E_NO_ROOM)
            return
        member = p.hid in r.members
        if op == RQ_JOIN:
            if member:
                return
            if r.private and p.hid not in r.invites:
                return self._no(p, rid, op, E_PRIVATE)
            if r.phase in (PH_LOADING, PH_WAITING):
                return self._no(p, rid, op, self._busy(r))
            if len(r.members) >= ROOM_MEMBERS:
                return self._no(p, rid, op, E_FULL)
            invited = p.hid in r.invites
            # while the game runs: in as a watcher, not into that game; a seat or the line for the next one
            self._add(r, p.hid, watch=bool(a) or r.phase == PH_PLAYING)
            self._say(r, "%s %s" % (self.name_of(p.hid, r), "accepted the invite" if invited else "joined the room"))
            self._changed(r, "%s joined%s" % (p.label(), " (invited)" if invited else ""))
        elif op == RQ_DECLINE:
            if p.hid in r.invites:
                r.invites.remove(p.hid)
                self._tell("%s declined the invite" % self.name_of(p.hid, r))
                self._changed(r, "%s declined the invite" % p.label())
        elif not member:
            if op != RQ_LEAVE:
                self._no(p, rid, op, E_NO_ROOM)
        elif op == RQ_LEAVE:
            self._remove(r, p.hid, "%s left" % p.label())
        elif op in (RQ_WAIT, RQ_UNWAIT):
            err = self._wait(r, p.hid, op == RQ_WAIT)
            if err:
                self._no(p, rid, op, err)
        elif op in (RQ_READY, RQ_UNREADY):
            err = self._mark_ready(r, p.hid, op == RQ_READY)
            if err:
                self._no(p, rid, op, err)
        elif r.playing and op in (RQ_TAKE, RQ_DETACH):
            self._no(p, rid, op, self._busy(r))
        elif op == RQ_TAKE:
            if a >= len(r.seats) or (r.seats[a] and r.seats[a][0] != p.hid):
                return self._no(p, rid, op, E_SEAT)
            self._move(r, p.hid, a)
            r.requests.pop(p.hid, None)
            self._changed(r, "%s took P%d" % (p.label(), a + 1))
        elif op == RQ_DETACH:
            self._move(r, p.hid, None)
            self._changed(r, "%s watches" % p.label())
        elif op == RQ_REQUEST:
            if a == SEAT_NONE:
                r.requests.pop(p.hid, None)
            elif a < len(r.seats):
                r.requests[p.hid] = a
            else:
                return self._no(p, rid, op, E_SEAT)
            self._changed(r, "%s asks for %s" % (p.label(), "P%d" % (a + 1) if a != SEAT_NONE else "nothing"))

    def _no(self, p, rid, op, code):
        for _ in range(2):
            self.L._send(D_ROOM_NO, struct.pack(">IBB", rid, op, code), p)

    # -- a member's side --

    def _req(self, r, op, a=0):
        p = self.L.peers.get(r.host)
        if p is None or not p.sess:
            return E_NO_PEER
        for _ in range(3):
            self.L._send(D_ROOM_REQ, struct.pack(">IBB", r.rid, op, a), p)
        return 0

    def _on_room(self, p, body):
        now = self.L.clock()
        r = room_unpack(body, now)
        if r is None:
            return
        old = self.rooms.get(r.rid)
        if r.host != p.hid and (old is None or old.host != p.hid):
            return                      # only the host sends its room (or hands it on)
        if old is not None and p.hid != old.host and r.ver <= old.ver:
            return
        if old is not None and r.host == old.host and r.ver < old.ver:
            old.heard = now             # an older copy that arrived late (a switch sends several at once)
            return
        me = self.L.hid
        if self.mine == r.rid and old is not None:
            if r.news[0] != old.news[0] and r.news[1]:
                self._tell(r.news[1])
            elif r.host != old.host and r.host != me:
                self._tell("%s is gone - %s is the host now" % (self.name_of(old.host, old), self.name_of(r.host, r)))
        if r.ended and old is not None and old.ended != r.ended and self.cur and self.cur[:2] == (r.rid, r.ended):
            cur = self.cur          # the room may already carry the next start (a switch): end the one we are in
            self._end_here(dict(sid=cur[3], game=cur[2], kind=0, stamp=cur[1]), "the host ended the game")
        if old is not None and old.host == me and p.hid != me:
            log.info("room %08X: %s holds it now", r.rid, p.label())
        if r.closed:
            self.rooms.pop(r.rid, None)
            if self.mine == r.rid:
                self.mine = None
                self.note = (E_NO_ROOM, now + ROOM_NOTE_S)
                log.info("room %08X closed", r.rid)
            if self.cur and self.cur[0] == r.rid:
                self._unstart("the room closed")
            return
        r.away = {h for h in r.members if self.reconnecting(h)}    # a member made host does not say it again
        if old is not None:
            r.start_t = old.start_t if old.stamp == r.stamp else now
        elif r.start:
            r.start_t = now
        self.rooms[r.rid] = r
        if me not in r.invites:
            self.declined.discard(r.rid)
        if me in r.members:
            if self.mine not in (None, r.rid):
                self.leave()
            if self.mine != r.rid:
                log.info("in room %08X (host %s)", r.rid, p.label())
            self.mine = r.rid
        elif self.mine == r.rid:
            self.mine = None
            log.info("no longer in room %08X", r.rid)
        cur = self.cur
        if cur and cur[0] == r.rid:
            st = r.start
            if self.mine != r.rid or st is None or st["stamp"] != cur[1] or me not in self._included(st):
                self._unstart("no longer in that start")
            elif r.phase == PH_IDLE:
                self._unstart("the game is over" if old is not None and old.phase == PH_PLAYING else
                              "the host cancelled the start")
            else:
                self._sync_ls(st)
        self._maybe_start(r)

    def _on_no(self, p, body):
        if len(body) >= 6:
            rid, op, code = struct.unpack(">IBB", body[:6])
            self.note = (code, self.L.clock() + ROOM_NOTE_S)
            log.info("room %08X: %s refused request %d (error %d)", rid, p.label(), op, code)

    def _maybe_start(self, r):
        st = r.start
        if not st or r.phase not in (PH_LOADING, PH_WAITING) or self.done.get(r.rid) == st["stamp"]:
            return
        self.done[r.rid] = st["stamp"]
        me = self.L.hid
        if me not in st["plays"] and me not in st["watchers"]:
            if me in r.members and not self.has_game(me, st["game"]):
                self._tell("You don't have %s" % (r.title or "the game"))
            return
        if self.cur:
            self._unstart("a new start")
        self.cur = (r.rid, st["stamp"], st["game"], st["sid"])
        L = self.L
        now = L.clock()
        L.want_t = max(L.want_t, L.want_done_t) + 1
        L.want, L.want_until, L.want_launch, L.want_pick = st["game"], now + WANT_S, False, True
        if st["kind"] == K_RELAY:
            self.mate = next((h for h in st["plays"] if h and h != me), None)
        else:
            if L.ls is None:
                L.ls = Lockstep(L)
            L.ls.configure_room(dict(st, t=now, dmode=r.dmode))
        seat = st["plays"].index(me) if me in st["plays"] else None
        log.info("room %08X starts %08X %s: %s", r.rid, st["game"], r.title,
                 "P%d of %d" % (seat + 1, len(st["plays"])) if seat is not None else "watching")
        L.discs.begin(r.rid, st["stamp"], st["game"], r.title,
                      [("P%d" % (i + 1), h) for i, h in enumerate(st["plays"]) if h] +
                      [("watching", h) for h in st["watchers"]])
        L._update_ready()
        L._info_all()
        self.on_start(st["game"])

    # -- every second or so --

    def tick(self, now):
        me = self.L.hid
        for r in list(self.rooms.values()):
            if r.host == me:
                for h in [h for h in r.members if h != me]:
                    p = self.L.peers.get(h)
                    if (p is None or p.state == "gone" or p.lflags & L_LEFT or
                            (p.state == "lost" and now - p.since >= ROOM_LOST_S)):
                        self._remove(r, h, "%s %s" % (self.name_of(h, r), "left the lobby" if p and p.lflags & L_LEFT
                                                      else "is gone"))
                if r.rid not in self.rooms:
                    continue
                r.invites = [h for h in r.invites if self._linked(h)]
                if r.count_end is not None and now >= r.count_end:
                    err, _ = self._start(r)             # the countdown ended: the load starts now
                    if err:
                        r.count_end = None
                        if err == E_NOBODY:
                            self._say(r, "The start stopped: nobody to play")
                        self._changed(r, "the countdown ended but the start could not (error %d)" % err)
                    if r.rid not in self.rooms:
                        continue
                if self._say_away(r):
                    self._changed(r)
                before = (dict(r.mflags), r.phase)
                self._step(r, now)
                self._flags(r)
                if (dict(r.mflags), r.phase) != before:
                    r.ver += 1
                    self._send_room(r)
                elif now >= self.next_send:
                    self._send_room(r)
                continue
            if (self.cur and self.cur[0] == r.rid and r.phase in (PH_LOADING, PH_WAITING) and r.expires is not None and
                    now >= r.expires + ROOM_LOST_S):
                self._unstart("the start lapsed")
            hp = self.L.peers.get(r.host)
            if now - r.heard < ROOM_LOST_S and hp is not None and hp.state == "linked":
                continue
            if r.rid != self.mine:
                self.rooms.pop(r.rid, None)
                continue
            nxt = self.next_host(r)
            if nxt is None:
                self.rooms.pop(r.rid, None)
                self.mine = None
                if self.cur and self.cur[0] == r.rid:
                    self._unstart("the room's host is gone")
                continue
            old = r.host
            r.heard = now
            r.host = nxt
            self._tell("%s is gone - %s the host now" % (self.name_of(old, r), "you are" if r.host == me else
                                                         self.name_of(r.host, r) + " is"))
            if r.host == me:
                log.info("room %08X: the host %s is gone; we are the host now", r.rid, self.name_of(old, r))
                r.members = [h for h in r.members if h != old]
                r.seats = [s if not s or s[0] != old else None for s in r.seats]
                r.requests.pop(old, None)
                r.count_end = None      # the old host's countdown: the new host starts again
                if r.phase in (PH_LOADING, PH_WAITING):
                    self._cancel(r, "the host is gone", send=False)
                st = r.start if r.phase == PH_PLAYING else None
                if st and st["kind"] != K_LOCKSTEP and old not in st["plays"]:
                    st = None           # a relay game the host only watched runs on between its two seats
                if st:                  # its game ends for everyone
                    r.ended = st["stamp"]
                    self._say(r, "%s is gone - game over, %s hosts" % (self.name_of(old, r), self.name_of(me)),
                              me_too=False)
                    self._set_phase(r, PH_IDLE, "the host is gone: its game is over")
                self._fill(r)
                self._changed(r)
                if st:
                    self._end_here(st, "the room's host is gone")
                    for _ in range(2):
                        self._send_room(r)
        if self.mate and not self.L.want:
            self.mate = None
        if self.asked:
            self._watch_ask(now)

    # -- this helper's player's actions --

    def create(self, private=False):
        if self.L._playing():
            return E_BUSY, 0
        if self.mine is not None:
            self.leave()
        now = self.L.clock()
        rid = struct.unpack(">I", os.urandom(4))[0] | 1
        r = Room(rid, self.L.hid, now)
        r.private = private
        self.rooms[rid] = r
        self.mine = rid
        self._add(r, self.L.hid)
        self._changed(r, "created (%s)" % ("private" if private else "public"))
        return 0, self.handle(rid)

    def join(self, rid, watch=False):
        r = self.rooms.get(rid)
        if r is None or r.closed:
            return E_NO_ROOM, 0
        if self.mine == rid:
            return 0, 0
        if r.private and not self.invited(r):
            return E_PRIVATE, 0
        if r.phase in (PH_LOADING, PH_WAITING):
            return self._busy(r), 0
        if self.mine is not None:
            self.leave()
        self.declined.discard(rid)
        log.info("room %08X: asking %s to join", rid, self.name_of(r.host, r))
        return self._req(r, RQ_JOIN, int(watch)), 0

    def leave(self):
        r = self.room()
        if r is None:
            return E_NO_ROOM, 0
        self._unstart("we left the room")
        self.mine = None
        self.mate = None
        if r.host == self.L.hid:
            self._remove(r, self.L.hid, "the host left")
        else:
            self._req(r, RQ_LEAVE)
            log.info("room %08X: left", r.rid)
        return 0, 0

    def answer(self, rid, yes):
        r = self.rooms.get(rid)
        if r is None:
            return E_NO_ROOM, 0
        if yes:
            return self.join(rid)
        self.declined.add(rid)
        log.info("room %08X: declined %s's invite", rid, self.name_of(r.host, r))
        return self._req(r, RQ_DECLINE), 0

    def invite(self, hid):
        """Invite a player to our room (a private one is made if we are in none). A player whose Saturn shows no
        rooms is asked to play instead (the 1:1 ask): arg 1."""
        p = self.L.peers.get(hid)
        if p is None or p.state != "linked" or p.lflags & L_LEFT:
            return E_NO_PEER, 0
        if not self.rooms_client(hid):
            return self.L.ask_peer(p.idx), 1
        if self.mine is None:
            err, _ = self.create(private=True)
            if err:
                return err, 0
        r = self.room()
        if r.host != self.L.hid:
            return E_NOT_HOST, 0
        if hid in r.members:
            return 0, 0
        if hid not in r.invites:
            if len(r.members) + len(r.invites) >= ROOM_MEMBERS:
                return E_FULL, 0
            r.invites.append(hid)
            self._changed(r, "invited %s" % p.label())
        return 0, 0

    def _host_room(self):
        r = self.room()
        if r is None:
            return None, E_NO_ROOM
        if r.host != self.L.hid:
            return None, E_NOT_HOST
        return r, 0

    def set_game(self, game, title=None):
        """Host: the room's game; arg = members without it (they are left out when it starts)."""
        r, err = self._host_room()
        if err:
            return err, 0
        if r.phase == PH_PLAYING:
            return E_PLAYING, 0
        if r.phase != PH_IDLE or r.count_end is not None:
            self._cancel(r, "the host picked another game", send=False)
        r.game = game
        r.title = title if title is not None else (self.title_of(game) or self.L.title_for(game) or "")
        self._set_seats(r, self._nseats(r))
        moves = self._seat_owners(r)
        if moves:
            self._say(r, ", ".join("%s to P%d" % (self.name_of(h, r), s + 1) for h, s in moves) + ": has the game")
        missing = [h for h in r.members if not self.has_game(h, game)] if game else []
        self._changed(r, "game %08X %s, %d seats%s" % (game, r.title, len(r.seats), "; no game here: " + ", ".join(
            self.name_of(h, r) for h in missing) if missing else ""))
        return 0, len(missing)

    def set_delay_mode(self, mode):
        """Host: how the lockstep input delay moves (DM_*); the game's lockstep host acts on it, from now on."""
        r, err = self._host_room()
        if err:
            return err, 0
        if not 0 <= mode < len(DELAY_MODES):
            return E_BAD_BODY, 0
        if r.dmode != mode:
            r.dmode = mode
            self._changed(r, "input delay %s" % DELAY_MODES[mode])
        return 0, mode

    def set_private(self, private):
        r, err = self._host_room()
        if err:
            return err, 0
        if r.private != private:
            r.private = private
            self._changed(r, "private" if private else "public")
        return 0, 0

    def seat(self, hid, seat):
        """Host: move anyone (seat None: watch). Anyone else: take an open seat, or watch (detach)."""
        r = self.room()
        if r is None:
            return E_NO_ROOM, 0
        if hid not in r.members or (seat is not None and seat >= len(r.seats)):
            return E_SEAT, 0
        me = self.L.hid
        live = self._live_ports(r) if r.host == me else None
        if live:
            return self._move_live(r, hid, seat, live)
        if r.playing:
            return self._busy(r), 0
        if r.host == me:
            self._move(r, hid, seat)
            r.requests.pop(hid, None)
            self._changed(r, "%s %s" % (self.name_of(hid, r), "to P%d" % (seat + 1) if seat is not None else "watches"))
            return 0, 0
        if hid != me:
            return E_NOT_HOST, 0
        if seat is None:
            return self._req(r, RQ_DETACH), 0
        if r.seats[seat] and r.seats[seat][0] != me:
            return E_SEAT, 0
        return self._req(r, RQ_TAKE, seat), 0

    def request(self, seat):
        """Not the host: ask the host for a seat (None: withdraw it)."""
        r = self.room()
        if r is None:
            return E_NO_ROOM, 0
        if r.host == self.L.hid:
            return E_NOT_HOST, 0
        if seat is not None and seat >= len(r.seats):
            return E_SEAT, 0
        self.asked = None if seat is None else [r.rid, seat, self.L.clock(), False]
        return self._req(r, RQ_REQUEST, SEAT_NONE if seat is None else seat), 0

    def _watch_ask(self, now):
        """Our seat request: told when the host ignores it, withdrawn when it goes unanswered."""
        rid, seat, t, seen = self.asked
        r = self.room()
        me = self.L.hid
        if r is None or r.rid != rid or r.host == me or r.seat_of(me) == seat:
            self.asked = None
        elif me in r.requests:
            self.asked[3] = True
            if now - t >= REQ_WAIT_S:
                self.asked = None
                self._req(r, RQ_REQUEST, SEAT_NONE)
                self._tell("No answer from the host for P%d" % (seat + 1))
        elif seen:
            self.asked = None
            self._tell("The host did not give you P%d" % (seat + 1))
        elif now - t >= REQ_WAIT_S:
            self.asked = None

    def grant(self, hid, yes):
        """Host: give a member the seat it asked for (swapping), or ignore the request."""
        r, err = self._host_room()
        if err:
            return err, 0
        if hid not in r.requests:
            return E_NO_PEER, 0
        live = self._live_ports(r)
        if yes and live:
            return self._move_live(r, hid, r.requests[hid], live)
        if yes and r.playing:
            return self._busy(r), 0
        seat = r.requests.pop(hid)
        if yes:
            self._move(r, hid, seat)
        self._changed(r, "%s P%d for %s" % ("gave" if yes else "ignored", seat + 1, self.name_of(hid, r)))
        return 0, 0

    def start(self):
        """Host: every seated console with the game (and, in a lockstep game, every watcher) loads it and goes in.
        It counts down START_COUNT_S first, whoever hosts (every member's STATE seconds and the page show it; a pings
        client's ROOM the ms left); the load starts when it ends (tick), the host's cancel (DEC_CANCEL) clears it.
        Pressed again: it stands."""
        r, err = self._host_room()
        if err:
            return err, 0
        if r.count_end is not None:
            return 0, r.count_n                         # pressed again: the countdown stands
        return self._start(r, START_COUNT_S > 0)

    def _start(self, r, count=False):
        if not r.game:
            return E_NO_GAME, 0
        if r.phase in (PH_LOADING, PH_WAITING):
            return 0, sum(1 for h in r.start["plays"] if h)     # pressed again: the start already stands
        if r.playing:
            return E_PLAYING, 0
        used, kind, pad, delay = game_seats(r.title, r.game)
        plays = [s[0] if s and self._can_play(s[0]) and self.has_game(s[0], r.game) else None for s in r.seats[:used]]
        while kind == K_LOCKSTEP and len(plays) > 1 and plays[-1] is None:
            plays.pop()                 # the pads past the last seated player are not plugged in
        players = [h for h in plays if h]
        # every other member with the game runs it too (seated past the game's ports or watching), so the host can
        # seat it while it plays
        watchers = [h for h in r.members if kind == K_LOCKSTEP and h not in players and self._can_play(h) and
                    self.has_game(h, r.game)]
        if (kind == K_RELAY and len(players) != 2) or not players or len(set(players) | set(watchers)) < 2:
            return E_NOBODY, 0      # a host alone waits for someone
        if count:
            r.count_end, r.count_n = self.L.clock() + START_COUNT_S, len(players)
            self._say(r, "Starting in %.0f s" % START_COUNT_S)     # a disc that shows no idle seconds reads this
            self._changed(r, "the start counts down %.0f s" % START_COUNT_S)
            return 0, len(players)
        r.count_end = None
        me = self.L.hid
        r.stamp += 1
        r.start = dict(stamp=r.stamp, sid=struct.unpack(">I", os.urandom(4))[0] | 1, game=r.game, kind=kind,
                       delay=delay, pad=pad, lshost=me if me in plays or me in watchers else players[0],
                       plays=plays, watchers=watchers, go=False)
        now = self.L.clock()
        r.phase, r.playing, r.start_t, r.over_since = PH_LOADING, True, now, None
        r.ready = []                    # said for this game: the next one is asked afresh
        r.deadline, r.expires = now + START_LOAD_S, now + START_EXPIRE_S
        left = [h for h in r.members if h not in plays and h not in watchers]
        lack = [self.name_of(h, r) for h in left if not self.has_game(h, r.game)]
        if lack:
            self._say(r, "%s %s have %s" % (", ".join(lack), "doesn't" if len(lack) == 1 else "don't",
                                            r.title or "the game"))
        self._changed(r, "start %08X %s: %d playing, %d watching%s" % (
            r.game, r.title, len(players), len(watchers),
            "; left out: " + ", ".join(self.name_of(h, r) for h in left) if left else ""))
        self._maybe_start(r)
        return 0, len(players)

    def decide(self, what):
        """Host, while the start waits for consoles that did not load: start without them, wait, or cancel. Arg: how
        many were missing. Pressed when no start stands: nothing happens."""
        r, err = self._host_room()
        if err:
            return err, 0
        if r.count_end is not None and what == DEC_CANCEL:   # the countdown: it stops, nothing loads
            return self._stop_count(r)
        if r.phase not in (PH_LOADING, PH_WAITING) or not r.start:
            return 0, 0
        missing = self.missing(r)
        names = ", ".join(self.name_of(h, r) for h in missing) or "nobody"
        if what == DEC_GO:
            r.start["go"] = True
            r.phase = PH_LOADING
            self._sync_ls(r.start)
            self._changed(r, "the host starts without %s" % names)
        elif what == DEC_WAIT:
            r.phase, r.deadline = PH_LOADING, self.L.clock() + START_LOAD_S
            self._changed(r, "the host waits %.0f s more for %s" % (START_LOAD_S, names))
        elif what == DEC_CANCEL:
            self._say_cancelled(r)
            self._cancel(r, "the host cancelled it")
        else:
            return E_BAD_BODY, 0
        return 0, len(missing)

    def _end_here(self, st, why):
        """The room's game ends on this console: its lockstep session or relay, and any start still pending."""
        L = self.L
        if st:
            if L.ls is not None and L.ls.sid is not None and L.ls.sid == st["sid"]:
                L.ls.back_to_room()             # our console is sent back, never left waiting in the game
                L.ls.on_release(why)
            elif st["kind"] != K_LOCKSTEP and L.patch is not None and L.patch.game == st["game"]:
                L.end_patch(why)
        if self.cur and st and self.cur[1] == st["stamp"]:
            self._unstart(why)

    def _say_cancelled(self, r):
        self._say(r, "%s cancelled the start" % self.name_of(self.L.hid), me_too=False)
        self._tell("Start cancelled")       # else our own "Starting in" stands until NEWS_S

    def _stop_count(self, r):
        r.count_end = None
        self._say_cancelled(r)
        self._changed(r, "the host cancelled the countdown")
        return 0, 0

    def end_game(self):
        """Host: the room's game ends for everyone (a start that is loading, or counting down, is cancelled); they are
        back in the room."""
        r, err = self._host_room()
        if err:
            return err, 0
        self.switching = None
        if r.count_end is not None and r.phase == PH_IDLE:  # an older disc's way to cancel: it has no DECIDE when idle
            return self._stop_count(r)
        name = self.name_of(self.L.hid)
        if r.phase in (PH_LOADING, PH_WAITING):
            self._say_cancelled(r)
            self._cancel(r, "the host cancelled it")
            return 0, 0
        if r.phase != PH_PLAYING:
            return 0, 0
        st = r.start
        r.ended = st["stamp"] if st else 0
        self._say(r, "%s ended the game - back to the room" % name, me_too=False)
        self._set_phase(r, PH_IDLE, "the host ended the game")
        self._changed(r)
        self._end_here(st, "the host ended the game")
        for _ in range(2):
            self._send_room(r)
        return 0, 0

    def switch(self, game=0):
        """Host: every console in the room leaves its game and starts game (0: the room's game again). A lockstep game
        this helper hosts stops every console at one frame first; a relay game ends for everyone first."""
        r, err = self._host_room()
        if err:
            return err, 0
        game = game or r.game
        if not game:
            return E_NO_GAME, 0
        L, st = self.L, r.start
        name = self.name_of(L.hid)
        title = r.title if game == r.game else (self.title_of(game) or L.title_for(game))
        what = "restarts %s" % (title or "the game") if game == r.game else "switches everyone to %s" % (
            title or "%08X" % game)
        if r.phase == PH_PLAYING and st:
            ls = L.ls
            if st["kind"] == K_LOCKSTEP and ls is not None and ls.sid == st["sid"] and ls.host and ls.relay:
                if self.switching and self.switching[0] == r.rid:
                    self.switching = (r.rid, game)
                    ls.stop_all(game, lambda rid=r.rid: self._switch_go(rid))
                    return 0, 0
                self.switching = (r.rid, game)
                self._say(r, "%s %s" % (name, what), me_too=False)
                self._changed(r, "the host %s" % what)
                ls.stop_all(game, lambda rid=r.rid: self._switch_go(rid))
                return 0, 0
            self.end_game()
            self._say(r, "%s %s" % (name, what), me_too=False)
        elif r.phase in (PH_LOADING, PH_WAITING):
            self._say(r, "%s %s" % (name, what), me_too=False)
            self._cancel(r, "the host switches the game")
        self.switching = (r.rid, game)
        return self._switch_go(r.rid)

    def _switch_go(self, rid):
        """The switch's start: the room's game, then a start as the host's Start press makes."""
        sw, self.switching = self.switching, None
        r = self.room()
        if not sw or sw[0] != rid or r is None or r.rid != rid or r.host != self.L.hid:
            return E_NO_ROOM, 0
        if r.phase != PH_IDLE:
            self._set_phase(r, PH_IDLE, "the switch's game is over")
        if sw[1] != r.game:
            err, _ = self.set_game(sw[1])
            if err:
                return err, 0
        err, n = self.start()
        if err:
            log.info("room %08X: the switch to %08X did not start (error %d)", rid, sw[1], err)
        return err, n

    def kick(self, hid):
        """Host: take a member out of the room (it can join again)."""
        r, err = self._host_room()
        if err:
            return err, 0
        if hid == self.L.hid or hid not in r.members:
            return E_SEAT, 0
        if r.phase == PH_PLAYING:
            return E_PLAYING, 0
        name = self.name_of(hid, r)
        self._remove(r, hid, "the host removed %s" % name, news="%s removed %s from the room" % (
            self.name_of(self.L.hid), name))
        return 0, 0

    def set_ready(self, yes=True):
        """Say we are ready (or not) for the room's next game: every member sees it; Start does not wait for it."""
        r = self.room()
        if r is None:
            return E_NO_ROOM, 0
        if r.host == self.L.hid:
            return self._mark_ready(r, self.L.hid, yes), 0
        return self._req(r, RQ_READY if yes else RQ_UNREADY), 0

    def _mark_ready(self, r, hid, yes):
        """Host: hid is ready (or not); refused while a start loads or the game plays."""
        if self._busy(r):
            return self._busy(r)
        if yes == (hid in r.ready):
            return 0
        if yes:
            r.ready.append(hid)
        else:
            r.ready.remove(hid)
        self._changed(r, "%s %s" % (self.name_of(hid, r), "is ready" if yes else "is not ready"))
        return 0

    def wait(self, yes=True):
        """Join (or leave) the room's wait line: the next game's free seats go to it."""
        r = self.room()
        if r is None:
            return E_NO_ROOM, 0
        if r.host == self.L.hid:
            return self._wait(r, self.L.hid, yes), 0
        return self._req(r, RQ_WAIT if yes else RQ_UNWAIT), 0

    def countdown(self):
        """Seconds our room's start has left (to the load while the host's Start counts down, to the host's question
        while loading, to its lapse while the host decides); while it plays without us, until our side of a relay game
        gives up waiting for it; or None."""
        r = self.room()
        pt = self.L.patch
        if r is not None and r.phase == PH_PLAYING and pt is not None and pt.held_since is not None:
            return max(0, int(pt.held_since + HELD_S - self.L.clock() + 0.999))
        if r is not None and r.phase == PH_IDLE and r.count_end is not None:
            return max(0, int(r.count_end - self.L.clock() + 0.999))
        if r is None or r.phase not in (PH_LOADING, PH_WAITING):
            return None
        t = r.deadline if r.phase == PH_LOADING and not (r.start and r.start.get("go")) else r.expires
        return None if t is None else max(0, int(t - self.L.clock() + 0.999))

    def do(self, op, **kw):
        """The actions by name, for the Saturn and the browser companion."""
        fn = {"create": self.create, "join": self.join, "leave": self.leave, "invite": self.invite,
              "answer": self.answer, "game": self.set_game, "private": self.set_private, "delay": self.set_delay_mode,
              "seat": self.seat,
              "request": self.request, "grant": self.grant, "start": self.start, "decide": self.decide,
              "end": self.end_game, "kick": self.kick, "switch": self.switch, "wait": self.wait}[op]
        return fn(**kw)

    def leave_all(self, why):
        if self.mine is not None:
            log.info("leaving our room: %s", why)
            self.leave()

    # -- what a player sees --

    def view(self):
        """The lobby and our room as plain data (the browser companion's JSON)."""
        me = self.L.hid

        def who(h, r=None):
            return {"id": h.hex(), "name": self.name_of(h, r), "me": h == me}
        rooms = []
        for r in self.listed():
            rooms.append({"id": "%08x" % r.rid, "host": who(r.host, r), "game": "%08x" % r.game, "title": r.title,
                          "private": r.private, "playing": r.playing, "seats": len(r.seats), "taken": r.taken(),
                          "members": len(r.members), "mine": r.rid == self.mine, "invited": self.invited(r)})
        out = {"me": who(me), "rooms": rooms, "room": None,
               "players": [who(p.hid) for p in self.L.shown() if p.state == "linked" and not self.in_room(p.hid)]}
        r = self.room()
        if r is not None:
            host = r.host == me
            out["room"] = {
                "id": "%08x" % r.rid, "host": who(r.host, r), "i_host": host, "game": "%08x" % r.game,
                "title": r.title, "private": r.private, "playing": r.playing, "delay_mode": DELAY_MODES[r.dmode],
                "seats": [dict(who(s[0], r), seat=i, pad=s[1], flags=r.mflags.get(s[0], 0)) if s else {"seat": i}
                          for i, s in enumerate(r.seats)],
                "watching": [dict(who(h, r), flags=r.mflags.get(h, 0)) for h in r.members if r.seat_of(h) is None],
                "invited": [who(h, r) for h in r.invites],
                "waiting": [who(h, r) for h in r.line],
                "requests": [dict(who(h, r), seat=s) for h, s in r.requests.items()],
                "phase": ("idle", "loading", "waiting", "playing")[r.phase], "secs": self.countdown(),
                "used": game_seats(r.title, r.game)[0] if r.game else ROOM_SEATS_MAX,
                "not_loaded": [who(h, r) for h in (self.missing(r) if r.phase in (PH_LOADING, PH_WAITING) else [])],
                "can": (["game", "private", "delay", "seat", "grant", "invite", "start", "wait", "leave"] if host else
                        ["take", "detach", "request", "wait", "leave"])}
        return out

    def _idx(self, h):
        if h == self.L.hid:
            return 0
        p = self.L.peers.get(h)
        return p.idx if p is not None and p.state != "gone" else None

    def rooms_rows(self):
        me = self.L.hid
        rows = []
        for r in self.listed():
            fl = ((RF_PRIVATE if r.private else 0) | (RF_PLAYING if r.playing else 0) |
                  (RF_MINE if r.rid == self.mine else 0) | (RF_HOST if r.host == me else 0) |
                  (RF_INVITED if self.invited(r) else 0))
            idx = [x for x in (self._idx(h) for h in r.members) if x is not None][:ROOM_MEMBERS]
            host = self._idx(r.host)
            rows.append(struct.pack(">BBIBBBB", self.handle(r.rid), fl, r.game, len(r.seats), r.taken(),
                                    len(r.members), 0xFF if host is None else host) +
                        bytes([len(idx)]) + bytes(idx) + _pack_str(self.name_of(r.host, r), 12))
        return rows

    def rooms_body(self, start):
        rows = self.rooms_rows()
        out, n = b"", 0
        for row in rows[start:]:
            if 4 + len(out) + len(row) > MAX_LEN - 2:
                break
            out += row
            n += 1
        return bytes([self.gen("rooms", rows), min(len(rows), 255), start, n]) + out

    def room_rows(self):
        r = self.room()
        if r is None:
            return []
        rows = []
        for i, s in enumerate(r.seats):
            if s:
                rows.append((s[0], self._seat_shown(r, i)))
        rows += [(h, SEAT_NONE) for h in r.members if r.seat_of(h) is None]
        rows += [(h, SEAT_INVITED) for h in r.invites]
        out = []
        for h, seat in rows:
            idx = self._idx(h)
            out.append(bytes([0xFF if idx is None else idx, seat, r.mflags.get(h, 0) if seat != SEAT_INVITED else 0,
                              r.requests.get(h, SEAT_NONE)]) + _pack_str(self.name_of(h, r), 12))
        return out

    def _seat_shown(self, r, seat):
        """Aether's menu has no seats past the game's (it reads them as P5 of 4): one there reads as watching."""
        return SEAT_NONE if self.L.pings_client and seat is not None and seat >= self.used(r) else seat

    def room_head(self):
        r = self.room()
        if r is None:
            code = self.note[0] if self.L.clock() < self.note[1] else 0
            return struct.pack(">BBIBBBB", 0, 0, 0, 0, SEAT_NONE, 0, code)
        me = self.L.hid
        fl = ((RF_PRIVATE if r.private else 0) | (RF_PLAYING if r.playing else 0) | RF_MINE |
              (RF_HOST if r.host == me else 0))
        seat = self._seat_shown(r, r.seat_of(me))
        host = self._idx(r.host)
        code = self.note[0] if self.L.clock() < self.note[1] else 0
        return struct.pack(">BBIBBBB", self.handle(r.rid), fl, r.game, len(r.seats), SEAT_NONE if seat is None else seat,
                           0xFF if host is None else host, code)

    def room_tail(self):
        """After the rows: the start's phase, the seats the game uses, the news, the next host and the delay mode (an
        older Saturn stops before them)."""
        r = self.room()
        seq, text = self.news_now(short=True)
        news = bytes([seq]) + _pack_str(text, NEWS_MAX)
        if r is None:
            return bytes([PH_IDLE, 0]) + news + bytes([0xFF, DM_ADAPTIVE])
        nxt = self.next_host(r)
        nxt = self._idx(nxt) if nxt is not None else None
        tail = (bytes([r.phase, self.used(r) if r.game else ROOM_SEATS_MAX]) + news +
                bytes([0xFF if nxt is None else nxt, r.dmode]))
        if not r.line and not r.ready and not self.L.pings_client:
            return tail
        # then each member row's place in the wait line, 0: not waiting, in the rows' order (an older client stops
        # before it); the invited rows after them carry none, so the first page always has room for a row
        rows = ([s[0] for s in r.seats if s] + [h for h in r.members if r.seat_of(h) is None])[:ROOM_MEMBERS]
        tail += bytes([len(rows)] + [r.line.index(h) + 1 if h in r.line else 0 for h in rows])
        if not self.L.pings_client:
            return tail
        # then, for Aether's menu, each member's ping (ms, 0xFFFF unknown, ours too): at most ROOM_PINGS
        held = rows[:ROOM_PINGS]
        pings = [0xFFFF if h == self.L.hid else self.L.ping_ms(self.L.peers.get(h)) for h in held]
        tail += bytes([len(pings)]) + b"".join(struct.pack(">H", v) for v in pings)
        # then who is ready: the member rows' count and a 16-bit mask, row 0 the lowest bit
        mask = sum(1 << i for i, h in enumerate(rows[:16]) if h in r.ready)
        # then ms until the host's Start countdown ends, 0: none runs (u16, big-endian)
        return tail + bytes([min(len(rows), 16)]) + struct.pack(">HH", mask, count_ms(r, self.L.clock()))

    def room_body(self, start):
        """One page of rows; the whole tail on the first page only (later ones end after phase and seats used)."""
        rows = self.room_rows()
        head, tail = self.room_head(), self.room_tail()
        gen = self.gen("room", (head, rows, tail))
        self.news_held = False
        if self.news[2] == float("inf"):
            self.news = self.news[:2] + (self.L.clock() + NEWS_S,) + self.news[3:]
        if start:
            tail = tail[:2]
        room = MAX_LEN - 2 - 1 - len(head) - 3 - len(tail)
        page = []
        for row in rows[start:start + ROOM_PAGE]:
            if len(row) > room and page:
                break
            page.append(row)
            room -= len(row)
        return bytes([gen]) + head + bytes([min(len(rows), 255), start, len(page)]) + b"".join(page) + tail

    def gens(self):
        return self.gen("rooms", self.rooms_rows()), self.gen("room", (self.room_head(), self.room_rows(), self.room_tail()))


def parse_ports(text):
    out = []
    for part in text.split(","):
        lo, _, hi = part.strip().partition("-")
        if lo:
            out += range(int(lo), int(hi or lo) + 1)
    return tuple(p for p in out if 0 < p < 65536)


def ping_in_step(ms, i):
    """ms still shows as PING_STEPS[i]: inside the step, or past an edge by less than PING_HOLD of it."""
    lo = PING_STEPS[i - 1] if i else 0
    hi = PING_STEPS[i]
    return lo - max(15, int(lo * PING_HOLD)) < ms <= hi + max(15, int(hi * PING_HOLD))


class Generations:
    """One-byte generations the Saturn compares with the list it holds: each moves on whenever its content changes,
    so two different contents never share one across a change (a hash of the content did, 1 in 256)."""

    def __init__(self):
        self.seen = {}

    def __call__(self, key, content):
        old = self.seen.get(key)
        if old is None:
            gen = random.randrange(1, 256)
        elif old[0] != content:
            gen = old[1] % 255 + 1
        else:
            return old[1]
        self.seen[key] = (content, gen)
        return gen


def parse_address(raw, default_port=DEFAULT_UDP_PORT):
    """"10.0.0.22", "10.0.0.22:20011" or the disc's "#10*0*0*22#" -> (ip, port), or None."""
    s = raw.strip().strip("#").replace("*", ".")
    host, _, port = s.partition(":")
    try:
        parts = [int(x) for x in host.split(".")]
        port = int(port) if port else default_port
    except ValueError:
        return None
    if len(parts) != 4 or not all(0 <= x <= 255 for x in parts) or not 0 < port < 65536:
        return None
    return ".".join(str(x) for x in parts), port


# ---- games: switchboard discs in the games folder, and loading one on a MiSTer ----

def _cue_track1(cue):
    """Track 01's file beside the cue if it is MODE1/2352, else None."""
    try:
        with open(cue, errors="replace") as f:
            text = f.read(65536)
    except OSError:
        return None
    m = re.search(r'FILE\s+"([^"]+)"[^\n]*\n\s*TRACK\s+0?1\s+MODE1/2352', text, re.I)
    return os.path.join(os.path.dirname(cue), m.group(1)) if m else None


def _iso_records(read, lba, size):
    raw = b"".join(read(lba + k) for k in range((size + SECTOR_USER - 1) // SECTOR_USER))[:size]
    i = 0
    while i < len(raw):
        n = raw[i]
        if n == 0:
            i = (i // SECTOR_USER + 1) * SECTOR_USER
            continue
        e = raw[i:i + n]
        if n < 34 or 33 + e[32] > n:
            return
        name = e[33:33 + e[32]].decode("ascii", "replace").split(";")[0].upper()
        yield name, struct.unpack("<I", e[2:6])[0], struct.unpack("<I", e[10:14])[0], bool(e[25] & 2)
        i += n


def xband_blob(cue):
    """XBAND/XBAND.BIN's bytes from a disc's Track 01, or None."""
    bin_path = _cue_track1(cue)
    if bin_path is None:
        return None
    try:
        with open(bin_path, "rb") as f:
            def read(lba):
                f.seek(lba * SECTOR + 16)
                return f.read(SECTOR_USER)
            pvd = read(16)
            if pvd[1:6] != b"CD001":
                return None
            root = (struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0])
            xb = next((r for r in _iso_records(read, *root) if r[0] == "XBAND" and r[3]), None)
            if xb is None:
                return None
            fb = next((r for r in _iso_records(read, xb[1], xb[2]) if r[0] == "XBAND.BIN" and not r[3]), None)
            if fb is None or fb[2] > 4 << 20:
                return None
            blob = b"".join(read(fb[1] + k) for k in range((fb[2] + SECTOR_USER - 1) // SECTOR_USER))[:fb[2]]
    except (OSError, struct.error, IndexError):
        return None
    return blob


def disc_id(data):
    """sbc_disc_id: zlib's CRC-32, 0 taken as 1 (0 is "unknown" on the wire)."""
    return zlib.crc32(data) & 0xFFFFFFFF or 1


def read_disc_ids(cue):
    """(match id, disc title, files id, whole id) from XBAND/XBAND.BIN's payload (mkdisc.py), or None if it has none.
    The ids are the switchboard's own (main.c disc_ids): from the payload on, and the whole file."""
    blob = xband_blob(cue)
    if blob is None:
        return None
    size = struct.calcsize(PAYLOAD_FMT)
    for magic in (b"FDP2", b"FDP3", b"FDP4", b"FDP5"):
        at = blob.find(magic)
        while at >= 0:
            extra = payload_extra(blob, at + size)
            if extra is not None and at + size + extra <= len(blob):
                v = struct.unpack(PAYLOAD_FMT, blob[at:at + size])
                match_id, lib, ip, fld = v[2], v[-3], v[-2], v[-1]
                if match_id and at + size + extra + sum(-(-n // 4) * 4 for n in (lib, ip, fld)) == len(blob):
                    return (match_id, v[6].split(b"\0", 1)[0].decode("ascii", "replace"), disc_id(blob[at:]),
                            disc_id(blob))
            at = blob.find(magic, at + 1)
    return None


def payload_extra(blob, end):
    """Bytes of mkdisc.py's payload past PAYLOAD_FMT (which ends at end): FDP3 a mailbox, FDP4 then the save, FDP5
    then the save's default (mkdisc.py's payload_extra is the same); None if it runs past the blob."""
    magic = blob[end - struct.calcsize(PAYLOAD_FMT):][:4]
    if magic == b"FDP5":
        if end + 24 > len(blob):
            return None
        return 24 + -(-struct.unpack(">H", blob[end + 22:end + 24])[0] // 4) * 4
    return {b"FDP2": 0, b"FDP3": 4, b"FDP4": 24}.get(magic)


def read_disc(cue):
    """(match id, disc title) from the payload mkdisc.py put in XBAND/XBAND.BIN, or None if it has none."""
    got = read_disc_ids(cue)
    return got[:2] if got else None


def is_lobby_disc(cue):
    """The lobby disc (lobby/mkdisc.py): its IP.BIN's product number."""
    bin_path = _cue_track1(cue)
    try:
        with open(bin_path, "rb") as f:
            f.seek(16)
            ip = f.read(0x30)
    except (OSError, TypeError):
        return False
    return ip[:16] == b"SEGA SEGASATURN " and ip[0x20:0x20 + len(LOBBY_PRODUCT)] == LOBBY_PRODUCT


class GameShelf:
    """The switchboard discs in the `online` folder of each Saturn games location (or the folders given), read in
    the background and kept by match id."""

    def __init__(self, folders=None, roots=None, clock=time.monotonic, depth=4, cache=None):
        self.roots = list(SATURN_ROOTS if roots is None else roots)
        self.folders = list(folders) if folders is not None else None     # None: the online folders found
        self.online_dirs = []
        self.clock, self.depth, self.cache = clock, depth, cache
        self.games = []                 # [{"id", "title", "cue", "mtime"}] in title order
        self.lobby = None               # the lobby disc's cue, if one is in an online folder
        self.gen = 0
        self.busy = False
        self.scanned = None
        self.lock = threading.Lock()
        self._seen = {}                 # cue -> (bin size, bin mtime, read_disc result)
        try:
            with open(cache) as f:      # the last scan's list, served until this scan ends
                self.games = [g for g in json.load(f) if os.path.isfile(g["cue"])]
        except (OSError, TypeError, ValueError, KeyError):
            pass

    def searched(self):
        return self.folders if self.folders is not None else self.online_dirs

    def plain(self):
        """No folder to read: a Saturn whose discs we cannot see (a DreamPi)."""
        return not self.searched()

    def _find_online(self):
        out = []
        for r in self.roots:
            try:
                names = sorted(os.listdir(r))
            except OSError:
                continue
            out += [os.path.join(r, n) for n in names
                    if n.lower() in ONLINE_FOLDERS and os.path.isdir(os.path.join(r, n))]
        return out

    def _cues(self, top):
        base = top.rstrip(os.sep).count(os.sep)
        for d, dirs, files in os.walk(top):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            if d.rstrip(os.sep).count(os.sep) - base >= self.depth:
                dirs[:] = []
            for f in sorted(files):
                if f.lower().endswith(".cue") and not f.startswith("."):
                    yield os.path.join(d, f)

    def scan(self):
        found, seen, lobby = {}, {}, None
        if self.folders is None:
            self.online_dirs = self._find_online()
        for top in self.searched():
            for cue in self._cues(top):
                b = _cue_track1(cue)
                try:
                    st = os.stat(b) if b else None
                except OSError:
                    st = None
                if st is None:
                    continue
                key = (st.st_size, st.st_mtime)
                old = self._seen.get(cue)
                got, lob = old[2:] if old and old[:2] == key else (read_disc_ids(cue), None)
                if lob is None:
                    lob = not got and is_lobby_disc(cue)
                seen[cue] = key + (got, lob)
                if lob and lobby is None:
                    lobby = cue
                if got and (got[0] not in found or st.st_mtime > found[got[0]]["mtime"]):
                    found[got[0]] = {"id": got[0], "title": got[1].upper()[:TITLE_MAX] or
                                     "GAME %08X" % got[0], "cue": cue, "mtime": st.st_mtime, "disc": list(got[2:])}
        games = sorted(found.values(), key=lambda g: (g["title"], g["id"]))
        with self.lock:
            self._seen = seen
            self.lobby = lobby
            if [(g["id"], g["title"], g["cue"]) for g in games] != [(g["id"], g["title"], g["cue"]) for g in self.games]:
                self.games = games
                self.gen = (self.gen + 1) & 0xFF
            self.scanned = self.clock()
        if self.cache:
            try:
                with open(self.cache + ".tmp", "w") as f:
                    json.dump(games, f)
                os.replace(self.cache + ".tmp", self.cache)
            except OSError as e:
                log.warning("games cache %s: %s", self.cache, e)
        log.info("games: %d switchboard disc%s in %s%s", len(games), "" if len(games) == 1 else "s",
                 ", ".join(self.searched()) or "(no games folder)",
                 "".join("\n  %08X %s: %s" % (g["id"], g["title"], g["cue"]) for g in games) +
                 ("\n  the lobby disc: %s" % lobby if lobby else ""))
        return games

    def scan_async(self):
        if self.folders == []:
            return
        with self.lock:
            if self.busy:
                return
            self.busy = True

        def run():
            try:
                self.scan()
            except Exception:
                log.exception("games scan")
            finally:
                with self.lock:
                    self.busy = False
        threading.Thread(target=run, daemon=True).start()

    def refresh(self):
        if self.folders == []:
            return
        if self.scanned is None or self.clock() - self.scanned > GAMES_RESCAN_S:
            self.scan_async()

    def find(self, game):
        with self.lock:
            return next((g for g in self.games if g["id"] == game), None)

    def listing(self):
        with self.lock:
            return [(g["id"], g["title"]) for g in self.games]

    def page(self, start, rows=None, gen=None, busy=None):
        """GAMES body: gen, flags, total, start, n, then n x {game u32, flags u8, title len+bytes}. rows: (id, flags,
        title) to page instead of our own list."""
        with self.lock:
            games, busy = list(self.games), self.busy if busy is None else busy
            gen = self.gen if gen is None else gen
        if rows is None:
            rows = [(g["id"], GAME_HERE, g["title"]) for g in games]
        out, n = b"", 0
        for gid, fl, title in rows[start:]:
            row = struct.pack(">IB", gid, fl) + _pack_str(title, TITLE_MAX)
            if 5 + len(out) + len(row) > MAX_LEN - 2:
                break
            out += row
            n += 1
        return bytes([gen & 0xFF, F_GAMES_BUSY if busy else 0, min(len(rows), 255), start, n]) + out

    def mgl_path(self, cue):
        """The cue as an MGL names it: relative to the Saturn games folder holding it, else absolute."""
        for r in self.roots:
            rel = os.path.relpath(cue, r)
            if not rel.startswith(os.pardir + os.sep) and rel != os.pardir:
                return rel
        return os.path.abspath(cue)


def pick_rows(mine, theirs):
    """The pick list for a pair: (id, flags, title), playable first. mine/theirs: {id: title}, or None for a Saturn
    whose discs nobody can see (it may own any of them)."""
    titles = {}
    for side in (theirs or {}), (mine or {}):
        titles.update(side)
    by_title = {}
    for side, d in (("mine", mine or {}), ("theirs", theirs or {})):
        for gid, t in d.items():
            by_title.setdefault((side, t), set()).add(gid)
    rows = []
    for gid, t in titles.items():
        here = mine is None or gid in mine
        there = theirs is None or gid in theirs
        fl = GAME_HERE if mine is not None and gid in mine else 0
        fl |= GAME_THEIRS if theirs is not None and gid in theirs else 0
        if here and there:
            fl |= GAME_PLAYABLE
        elif (not here and by_title.get(("mine", t))) or (not there and by_title.get(("theirs", t))):
            fl |= GAME_OTHER_VERSION
        rows.append((gid, fl, t))
    rows.sort(key=lambda r: (not r[1] & GAME_PLAYABLE, r[2], r[0]))
    return rows


class Launcher:
    """Loads a disc on a MiSTer: an MGL naming the NetLink core and the cue, then load_core on MiSTer_cmd."""

    def __init__(self, cmd=MISTER_CMD, mgl_dir=MGL_DIR, rbf=MISTER_RBF, clock=time.monotonic):
        self.cmd, self.mgl_dir, self.rbf, self.clock = cmd, mgl_dir, rbf, clock
        self.mgl = os.path.join(mgl_dir, MGL_NAME)
        self.sent_ino = self.sent_at = None

    def available(self):
        return bool(self.cmd) and os.path.exists(self.cmd)

    def write_mgl(self, path):
        esc = path.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
        text = ('<mistergamedescription>\n    <rbf>%s</rbf>\n    <file delay="5" type="s" index="0" path="%s"/>\n'
                '</mistergamedescription>\n' % (self.rbf, esc))
        tmp = self.mgl + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, self.mgl)

    def loading(self):
        """From our load_core until Main, restarted for the core, has made a new MiSTer_cmd (a write before is lost)."""
        if self.sent_ino is None:
            return False
        try:
            same = os.stat(self.cmd).st_ino == self.sent_ino
        except OSError:
            same = True
        if same and self.clock() - self.sent_at < LOAD_SETTLE_S:
            return True
        self.sent_ino = None
        return False

    def load(self):
        """Never blocks: a MiSTer_cmd with no reader fails instead (ENXIO)."""
        fd = os.open(self.cmd, os.O_WRONLY | os.O_NONBLOCK | getattr(os, "O_APPEND", 0))
        try:
            ino = os.fstat(fd).st_ino
            os.write(fd, ("load_core %s\n" % self.mgl).encode())
        finally:
            os.close(fd)
        self.sent_ino, self.sent_at = ino, self.clock()


class PlayerFile:
    """The stored name, in the daemon's netlink_player.txt format: the name and a newline."""

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path) as f:
                name = f.read().strip().upper()
        except (OSError, TypeError):
            return ""
        return name if NAME_RE.fullmatch(name) else ""

    def save(self, name):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            f.write(name + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)


# ---- the link test (linktest/, notes/design.md "Link test") ----

LT_UP, LT_ECHO, LT_PEER, LT_CTRL = 0xB1, 0xB2, 0xB3, 0xB4
LT_MIN = {LT_UP: 6, LT_ECHO: 6, LT_PEER: 8, LT_CTRL: 4}
LT_MAX = 1024               # bytes in one packet: the Saturn's receive buffer (linktest/lt.h LT_MAX)
LTC_CFG, LTC_REPORT, LTC_INFO, LTC_BYE, LTC_SWEEP = 0x01, 0x02, 0x03, 0x04, 0x05
LTC_PEERS, LTC_HREPORT, LTC_SET = 0x10, 0x11, 0x12
LTD_DATA, LTD_REFLECT, LTD_REPORT = 1, 2, 3
LTD_SATURN, LTD_WANT_REFLECT = 0x01, 0x02
LTP_IN, LTP_SATURN, LTP_REFLECTS, LTP_LOST = 0x01, 0x02, 0x04, 0x08     # PEERS row flags
LT_REPORT_S = 4.0
LT_PEERS_MIN_S = 1.0
LT_PEERS_S = 15.0
LT_FRESH_S = 15.0           # a peer's offsets, or its packets, older than this are unknown
LT_SAMPLES = 64
LT_SAMPLE_S = 10.0          # round trips older than this are left out: a setting's numbers are its own
LT_MATCH = 0x4C4E4B54       # the link test disc's match id (linktest/mkdisc.py)
LT_LOG = "sbhelper_linktest.csv"
LT_LOG_MAX = 8 << 20
LT_UNKNOWN = 0xFFFF
LT_RATES = ("every frame", "every 2nd frame", "every 4th frame", "every 8th frame", "bursts of 8 every 30")
LT_DIRS = ("up", "down", "both")
LT_DELAYS = (0, 2, 4, 8, 16, 30)
LT_EC = ("\\N3 (default)", "\\N0 off", "\\N2 required")
LT_COMP = ("unchanged", "%C0 off")
LT_MOD = ("unchanged", "+MS=V22B", "+MS=V32", "+MS=V32B", "+MS=V34")
LT_REP = ("W2 (default)", "\\V1")
LT_ACTIONS = {"redial": 1, "sweep": 2, "stop_sweep": 3, "redial_defaults": 1}
LT_DTE_BPS = 14400          # the NetLink's serial line to the Saturn: the most any CONNECT carries into it
LT_WIN_S = 1.5              # traffic to the Saturn the line may hold unacknowledged, in seconds of its CONNECT rate
LT_WIN_MIN = 512
LT_WIN_PKTS = 64            # a DreamPi's netlink.py hangs if its 128-chunk queue is full when a call ends
LT_ACK_S = 1.0              # no ack this long: count the line as draining at its CONNECT rate
LT_VERDICT = ("ok", "round trip", "loss", "queue full", "no echo")
LT_CSV = ("utc", "src", "connect", "size", "rate", "dir", "mode", "players", "rtt_n", "rtt_min", "rtt_med", "rtt_p90",
          "rtt_unit", "up_Bps", "down_Bps", "up_pps", "down_pps", "bad", "gaps", "resends", "overruns", "framing",
          "cts_low", "skipped", "steps_per_s", "stall_fields", "svc_gap_max_us", "draw_us_per_s", "ctl_up_Bps",
          "ctl_down_Bps", "peers")


def lt_pack(sync, head, total):
    """One link test packet of `total` bytes (at least its header): sync, length (a 0 then 2 bytes past 255), head,
    pad, check. The pad avoids the bytes control framing stuffs."""
    total = max(total, len(head) + 3)
    if total > 255:
        total = max(total, len(head) + 5)
    lenb = bytes([0, total >> 8, total & 0xFF]) if total > 255 else bytes([total])
    npad = total - 2 - len(lenb) - len(head)
    body = lenb + head + bytes(0x30 + ((i + head[0]) & 0x3F) for i in range(npad))
    return bytes([sync]) + body + bytes([ls_chk(body)])


class LtParser:
    """Link test packets out of a byte stream: (sync, head after the length, total length). Bytes before a sync
    byte (an A5 control frame) are skipped; a bad check drops one byte and hunts again. mins: each sync's shortest
    packet (lab mode adds B5-B7: helper/labwire.py LAB_MIN)."""

    def __init__(self, mins=None):
        self.mins = mins or LT_MIN
        self.buf = bytearray()
        self.bad = self.junk = 0

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = next((k for k, b in enumerate(self.buf) if b in self.mins), -1)
            if i < 0:
                self.junk += len(self.buf)
                self.buf.clear()
                return out
            if i:
                self.junk += i
                del self.buf[:i]
            if len(self.buf) < 2:
                return out
            n, hl = self.buf[1], 2
            if n == 0:
                if len(self.buf) < 4:
                    return out
                n, hl = self.buf[2] << 8 | self.buf[3], 4
                ok = 255 < n <= LT_MAX
            else:
                ok = n >= self.mins[self.buf[0]]
            if not ok:
                self.bad += 1
                del self.buf[:1]
                continue
            if len(self.buf) < n:
                return out
            pkt = bytes(self.buf[:n])
            if ls_chk(pkt[1:-1]) != pkt[-1]:
                self.bad += 1
                del self.buf[:1]
                continue
            del self.buf[:n]
            out.append((pkt[0], pkt[hl:-1], n))


def lt_stats(samples):
    """(n, min, median, 90th percentile) of the samples; None for each when there are none."""
    s = sorted(samples)
    if not s:
        return 0, None, None, None
    return len(s), s[0], s[len(s) // 2], s[min(len(s) - 1, (len(s) * 9) // 10)]


def _u16(v):
    return LT_UNKNOWN if v is None else max(0, min(0xFFFE, int(round(v))))


def _opt(v):
    return None if v == LT_UNKNOWN else v


class LinkTest:
    """The link test disc's stream on the local call: echo its packets, pass them to the peers it picked (whose
    helpers deliver them to their own Saturn, or bounce them back), and log both sides' numbers."""

    def __init__(self, links=None, clock=time.monotonic, log_path=None):
        self.L = links
        self.clock = clock
        self.log_path = log_path
        self.deliver = None             # bytes to our Saturn, while the call is in link test mode
        self.close_call = None
        self.active = False
        self.seen = False               # a link test has run since the helper started (the page keeps its numbers)
        self.lab = None                 # lab mode hook (helper/lab_mode.py): None unless --lab
        self.agent_notes = None
        self._reset()

    def _reset(self):
        now = self.clock()
        self.cfg = dict(run=0, size=16, rate=0, dir=2, mode=0, ec=0, comp=0, mod=0, rep=0, peers=[])
        self.parser = LtParser()
        self.connect = self.dial = ""
        self.sat_ver = 0
        self.since = self.win_t = now
        self.ended = None
        self.win = collections.Counter()
        self.tot = collections.Counter()
        self.last_seq = None
        self.echo_t = {}
        self.hrtt = collections.deque(maxlen=LT_SAMPLES)
        self.fps, self.fps_mark, self.fps_first = None, None, None
        self.sat, self.sat_t = None, None
        self.helper_view = None
        self.offs = {}                  # peer hid -> (median, minimum, t): its Saturn's offsets of ours
        self.from_peer = {}             # peer hid -> (kind, t): 1 its Saturn's packets came, 2 its helper reflected ours
        self.first_off = {}             # peer idx -> (t, kind, minimum offset): the drift's start, on our clock
        self.reflected = 0
        self.line_Bps = LT_DTE_BPS / 10.0
        self.tx_total = self.acked = 0
        self.ack_t = self.decay_t = now
        self.unacked = collections.deque()      # tx_total after each packet not yet known delivered
        self.echo_mark = {}
        self.next_report = now + LT_REPORT_S
        self.peers_sig, self.peers_at = None, 0.0
        self.peers_wake = 0.0           # an unchanged list's next check by time (events are checked as they come)
        self.sweep = []

    # -- the call --

    def begin(self, body):
        """LT_GO: ver u8, CONNECT string len+bytes, dial settings len+bytes."""
        self._reset()
        self.active = self.seen = True
        self.sat_ver = body[0] if body else 0
        raw, off = _lenstr(body, 1, 80)
        self.connect = _ascii(raw) if raw is not None else ""
        raw, _ = _lenstr(body, off, 80) if raw is not None else (None, 0)
        self.dial = _ascii(raw) if raw is not None else ""
        m = re.search(r"\d{3,6}", self.connect)
        if m:
            self.line_Bps = min(int(m.group()), LT_DTE_BPS) / 10.0
        log.info("link test: begins (disc version %d); CONNECT %r; dial %r", self.sat_ver, self.connect or "unknown",
                 self.dial or "unknown")
        if self.lab:  # lab mode hook (helper/lab_mode.py)
            self.parser = self.lab.new_parser()
            self.lab.on_lt_go(body)
        self._csv(dict(src="begin", connect=self.connect, peers=self.dial))

    def end(self, why):
        if not self.active:
            return
        self.active = False
        if self.lab:  # lab mode hook (helper/lab_mode.py)
            self.lab.call_closed(why)
        self.ended = self.clock()
        log.info("link test: ends (%s) after %.0f s; %s", why, self.clock() - self.since,
                 " ".join("%s %d" % kv for kv in sorted(self.tot.items())))

    def _in_flight(self, now):
        """(bytes, packets) sent to the Saturn and not yet known delivered: its acks, else time at the CONNECT rate."""
        start = max(self.ack_t + LT_ACK_S, self.decay_t)
        if now > start:
            self.acked = min(self.tx_total, self.acked + int(self.line_Bps * (now - start)))
            self.decay_t = now
        while self.unacked and self.unacked[0] <= self.acked:
            self.unacked.popleft()
        return self.tx_total - self.acked, len(self.unacked)

    def _acked(self, mark, now):
        if mark is not None:
            self.acked = max(self.acked, mark)
            self.ack_t = now

    def _to_saturn(self, pkt, ctl=False):
        """Control always goes; data only while the line holds less than its window, so neither a page's command nor
        a DreamPi's call end waits behind a backlog. False: not sent."""
        if not (self.active and self.deliver):
            return False
        if self.lab and self.lab.holding():  # lab mode hook (helper/lab_mode.py): an SD or raw window holds every byte
            self.win["held"] += 1
            return False
        if not ctl:
            nb, npk = self._in_flight(self.clock())
            if nb + len(pkt) > max(LT_WIN_MIN, LT_WIN_S * self.line_Bps) or npk >= LT_WIN_PKTS:
                self.win["dropped"] += 1
                self.tot["dropped"] += 1
                return False
        if not self.deliver(pkt):
            return False
        self.tx_total += len(pkt)
        self.unacked.append(self.tx_total)
        self.win["tx"] += len(pkt)
        if ctl:
            self.win["ctl_tx"] += len(pkt)
        return True

    def _ctl_out(self, typ, body):
        return self._to_saturn(lt_pack(LT_CTRL, bytes([typ]) + body, 0), True)

    def from_saturn(self, data):
        now = self.clock()
        self.win["rx"] += len(data)
        if self.lab and self.lab.raw_in(data):  # lab mode hook (helper/lab_mode.py): a raw window's bytes
            return
        for sync, head, total in self.parser.feed(data):
            if self.lab and self.lab.on_packet(sync, head, total):  # lab mode hook (helper/lab_mode.py)
                continue
            if sync == LT_UP and len(head) >= 3:
                self._up(head, total, now)
            elif sync == LT_CTRL and head:
                self.win["ctl_rx"] += total
                self._ctrl(head[0], head[1:], now)
            else:
                self.tot["odd"] += 1
        self.tot["bad"] = self.parser.bad

    def _up(self, head, total, now):
        seq, t = head[0], head[1] << 8 | head[2]
        self.win["up_pkts"] += 1
        if self.last_seq is not None:
            d = (seq - self.last_seq) & 0xFF
            if d == 0 or d >= 128:
                self.tot["dups"] += 1
            else:
                self.tot["gaps"] += d - 1
                self.last_seq = seq
        else:
            self.last_seq = seq
        if len(head) >= 5:
            ack = head[3] << 8 | head[4]
            ts = self.echo_t.pop(ack >> 4, None) if ack & 0xF != 0xF else None
            if ack & 0xF != 0xF:
                self._acked(self.echo_mark.pop(ack >> 4, None), now)
            if ts is not None:
                r = now - ts - (ack & 0xF) / (self.fps or 60.0)
                if -0.05 <= r < 60.0:
                    self.hrtt.append((now, max(0.0, r)))
        size = self.cfg["size"] if self.cfg["dir"] in (1, 2) else 0
        if self._to_saturn(lt_pack(LT_ECHO, bytes(head[:3]), size)):
            self.echo_t[t & 0xFFF] = now
            self.echo_mark[t & 0xFFF] = self.tx_total
            self.win["echoes"] += 1
        if self.L:
            body = bytes([LTD_DATA, LTD_SATURN | LTD_WANT_REFLECT, seq]) + struct.pack(">HH", t, total)
            for idx in self.cfg["peers"]:
                p = self.L._peer_by_idx(idx)
                if p is not None and p.state == "linked":
                    self.L._send(D_LT, body, p)

    def _ctrl(self, typ, body, now):
        if typ in (LTC_CFG, ) and len(body) >= 11:
            self._take_cfg(body, "Saturn")
        elif typ == LTC_REPORT:
            self._report(body, now)
        elif typ == LTC_INFO:
            raw, off = _lenstr(body, 1, 80)
            if raw is not None:
                self.connect = _ascii(raw)
                raw, _ = _lenstr(body, off, 80)
                self.dial = _ascii(raw) if raw is not None else self.dial
            log.info("link test: CONNECT %r; dial %r", self.connect, self.dial)
        elif typ == LTC_SWEEP and len(body) >= 17:
            ph, size, pl, med, p90, up, down, gaps, skip, verdict = struct.unpack(">BHBHHHHHHB", body[:17])
            row = dict(phase="size" if ph == 1 else "players", size=size, players=pl, rtt_med=_opt(med),
                       rtt_p90=_opt(p90), up_Bps=up, down_Bps=down, gaps=gaps, skipped=skip,
                       verdict=LT_VERDICT[verdict] if verdict < len(LT_VERDICT) else str(verdict))
            self.sweep.append(row)
            log.info("link test sweep: %s step size %d B, %d players: round trip median %s p90 %s fields, up %d down "
                     "%d B/s, %d lost, %d not sent: %s", row["phase"], size, pl, row["rtt_med"], row["rtt_p90"], up,
                     down, gaps, skip, row["verdict"])
            self._csv(dict(src="sweep", size=size, players=pl, rtt_med=row["rtt_med"], rtt_p90=row["rtt_p90"],
                           rtt_unit="fields", up_Bps=up, down_Bps=down, gaps=gaps, skipped=skip,
                           peers="verdict " + row["verdict"], rate=row["phase"]))
        elif typ == LTC_BYE:
            log.info("link test: the Saturn leaves (BYE %d)", body[0] if body else 0)
            if self.close_call:
                self.close_call("link test BYE: the Saturn hangs up")

    def _take_cfg(self, body, who):
        run, size, rate, d, mode, ec, comp, mod, rep, n = struct.unpack(">BHBBBBBBBB", body[:11])
        peers = list(body[11:11 + n])
        cfg = dict(run=run, size=size, rate=rate, dir=d, mode=mode, ec=ec, comp=comp, mod=mod, rep=rep, peers=peers)
        if cfg != self.cfg:
            if {k: v for k, v in cfg.items() if k != "run"} != {k: v for k, v in self.cfg.items() if k != "run"}:
                self.hrtt.clear()
            self.cfg = cfg
            log.info("link test: %s set %s", who, self.cfg_text())
            self._csv(dict(src="cfg", peers=self.cfg_text()))

    def cfg_text(self):
        c = self.cfg
        mode = "free" if not c["mode"] else "lockstep window %d" % LT_DELAYS[min(c["mode"], len(LT_DELAYS)) - 1]
        return "%s, %d B, %s, %s, %s, players %s" % (
            "running" if c["run"] else "stopped", c["size"], LT_RATES[c["rate"]] if c["rate"] < len(LT_RATES) else "?",
            LT_DIRS[c["dir"]] if c["dir"] < len(LT_DIRS) else "?", mode,
            ",".join(self._name(i) for i in c["peers"]) or "none")

    def _name(self, idx):
        p = self.L._peer_by_idx(idx) if self.L else None
        return p.name if p is not None and p.name else "#%d" % idx

    def _report(self, b, now):
        if len(b) < 48:
            return
        v = struct.unpack(">IB" + "H" * 21, b[:47])
        frames, fps = v[0], v[1]
        (rn, rmin, rmed, rp90, up, down, upp, dnp, bad, gaps, res, oe, fe, cts, skip, steps, stall, gapus, drawus,
         cup, cdn) = v[2:]
        if self.fps_mark is not None and now > self.fps_mark[0] + 1.0:
            df = (frames - self.fps_mark[1]) & 0xFFFFFFFF
            self.fps = df / (now - self.fps_mark[0])
        self.fps_mark = (now, frames)
        if self.fps_first is None:
            self.fps_first = (now, frames)
        n = b[47]
        rows, off, out = [], 48, []
        for _ in range(n):
            if off + 7 > len(b):
                break
            idx, kind, med, mn, gp = struct.unpack(">BBHHB", b[off:off + 7])
            off += 7
            row = dict(idx=idx, kind=kind, off_med=_opt(med), off_min=_opt(mn), gaps=gp, drift=None)
            first = self.first_off.get(idx)
            if row["off_min"] is None or not kind:
                self.first_off.pop(idx, None)
            elif first is None or first[1] != kind:
                self.first_off[idx] = (now, kind, row["off_min"])
            elif now - first[0] >= 20.0:
                d = ((row["off_min"] - first[2] + 0x8000) & 0xFFFF) - 0x8000
                row["drift"] = round(d * 60.0 / (now - first[0]), 1)
            rows.append(row)
        self.sat = dict(frames=frames, fps=fps, rtt_n=rn, rtt_min=_opt(rmin), rtt_med=_opt(rmed), rtt_p90=_opt(rp90),
                        up_Bps=up, down_Bps=down, up_pps=upp, down_pps=dnp, bad=bad, gaps=gaps, resends=res,
                        overruns=oe, framing=fe, cts_low=_opt(cts), skipped=skip,
                        steps_per_s=None if steps == LT_UNKNOWN else steps / 10.0, stall_fields=stall,
                        svc_gap_max_us=_opt(gapus), draw_us_per_s=_opt(drawus), ctl_up_Bps=cup, ctl_down_Bps=cdn,
                        peers=rows)
        self.sat_t = now
        if self.L:
            for r in rows:
                p = self.L._peer_by_idx(r["idx"])
                r["name"] = p.name if p is not None else "#%d" % r["idx"]
                if p is not None and r["off_med"] is not None:
                    out.append(p.hid + struct.pack(">HH", r["off_med"], _u16(r["off_min"])))
            body = bytes([LTD_REPORT, len(out)]) + b"".join(out)
            for r in rows:
                p = self.L._peer_by_idx(r["idx"])
                if p is not None and p.state == "linked":
                    self.L._send(D_LT, body, p)
        ms = 1000.0 / (fps or 60)
        log.info("link test, Saturn's numbers: round trip %s fields (min/med/p90, n %d; %s ms median), up %d B/s %d/s, "
                 "down %d B/s %d/s, bad %d, lost %d, resent %d, overruns %d, framing %d, CTS low %s, not sent %d, "
                 "steps %s/s, stalled %d fields, UART gap max %s us, drawing %s us/s, control %d/%d B/s; peers %s",
                 "/".join("-" if x is None else str(x) for x in (self.sat["rtt_min"], self.sat["rtt_med"],
                                                                  self.sat["rtt_p90"])), rn,
                 "-" if self.sat["rtt_med"] is None else "%.0f" % (self.sat["rtt_med"] * ms), up, upp, down, dnp, bad,
                 gaps, res, oe, fe, "unknown" if cts == LT_UNKNOWN else cts, skip,
                 "-" if steps == LT_UNKNOWN else "%.1f" % (steps / 10.0), stall,
                 "unknown" if gapus == LT_UNKNOWN else gapus, "unknown" if drawus == LT_UNKNOWN else drawus, cup, cdn,
                 self._peer_text(rows) or "none")
        row = dict(src="saturn", rtt_unit="fields", peers=self._peer_text(rows))
        row.update({k: self.sat[k] for k in LT_CSV if k in self.sat and k != "peers"})
        self._csv(row)

    def _peer_text(self, rows):
        out = []
        for r in rows:
            mine = self.offs.get(self._hid(r["idx"]))
            rtt = self.peer_rtt(r, mine)
            out.append("%s:%s med %s min %s rtt %s drift %s lost %d" % (
                r.get("name") or "#%d" % r["idx"], ("-", "saturn", "echo")[min(r["kind"], 2)], r["off_med"],
                r["off_min"], "-" if rtt is None else rtt, "-" if r.get("drift") is None else r["drift"], r["gaps"]))
        return "; ".join(out)

    def _hid(self, idx):
        p = self.L._peer_by_idx(idx) if self.L else None
        return p.hid if p is not None else None

    def peer_rtt(self, row, theirs):
        """Saturn-to-Saturn round trip in fields: a reflected peer's offset is the round trip itself; two Saturns'
        offsets of each other add up to it (their clocks cancel). None when unknown."""
        if row["off_med"] is None:
            return None
        if row["kind"] == 2:
            return row["off_med"]
        if row["kind"] == 1 and theirs and self.clock() - theirs[2] < LT_FRESH_S:
            return ((row["off_med"] + theirs[0] + 0x8000) & 0xFFFF) - 0x8000
        return None

    # -- the peers --

    def on_datagram(self, p, body):
        if not body:
            return
        now = self.clock()
        kind = body[0]
        if kind >= 0x10:  # lab mode hook (helper/lab_mode.py): lab helpers' datagrams (an older helper ignores them)
            if self.agent_notes and self.agent_notes.on_datagram(p, body):
                return
            if self.lab:
                self.lab.on_datagram(p, body)
            return
        if kind == LTD_DATA and len(body) >= 7:
            fl, seq = body[1], body[2]
            t, n = struct.unpack(">HH", body[3:7])
            if self.active and p.idx in self.cfg["peers"]:
                self.from_peer[p.hid] = (1, now)
                self._to_saturn(lt_pack(LT_PEER, bytes([p.idx, seq, t >> 8, t & 0xFF, 0]), max(8, min(n, LT_MAX))))
                self.win["peer_pkts"] += 1
            elif fl & LTD_WANT_REFLECT:
                self.L._send(D_LT, bytes([LTD_REFLECT, seq]) + struct.pack(">HH", t, n), p)
                self.reflected += 1
        elif kind == LTD_REFLECT and len(body) >= 6:
            seq = body[1]
            t, n = struct.unpack(">HH", body[2:6])
            if self.active and p.idx in self.cfg["peers"]:
                self.from_peer[p.hid] = (2, now)
                self._to_saturn(lt_pack(LT_PEER, bytes([p.idx, seq, t >> 8, t & 0xFF, 1]), max(8, min(n, LT_MAX))))
                self.win["peer_pkts"] += 1
        elif kind == LTD_REPORT and len(body) >= 2:
            for k in range(body[1]):
                row = body[2 + 12 * k:14 + 12 * k]
                if len(row) == 12 and self.L and row[:8] == self.L.hid:
                    med, mn = struct.unpack(">HH", row[8:])
                    self.offs[p.hid] = (med, _opt(mn), now)

    def _linked(self):
        return sorted((p for p in self.L.peers.values() if p.state != "gone"), key=lambda p: p.idx) if self.L else []

    def _peers_body(self):
        rows = []
        now = self.clock()
        for p in self._linked():
            fl = (LTP_IN if p.idx in self.cfg["peers"] else 0) | (LTP_LOST if p.state != "linked" else 0)
            got = self.from_peer.get(p.hid)
            if got and now - got[1] < LT_FRESH_S:
                fl |= LTP_SATURN if got[0] == 1 else LTP_REFLECTS
            nb = (p.name or "?").encode("ascii", "replace")[:12]
            rows.append(bytes([p.idx, fl, len(nb)]) + nb)
            if len(rows) == MAX_PEERS:
                break
        return bytes([len(rows)]) + b"".join(rows)

    # -- every few seconds --

    def next_due(self):
        if not self.active:
            return None
        return max(0.0, min(self.next_report, max(self.peers_at + LT_PEERS_MIN_S, self.peers_wake)) - self.clock())

    def tick(self):
        if not self.active:
            return
        now = self.clock()
        if now >= self.peers_at + LT_PEERS_MIN_S:
            body = self._peers_body()
            if body != self.peers_sig or now >= self.peers_at + LT_PEERS_S:
                self.peers_sig, self.peers_at, self.peers_wake = body, now, 0.0
                self._ctl_out(LTC_PEERS, body)
            else:
                # Unchanged: every step still looks (a peer's packet or state change goes out on the step that brought
                # it), but nothing wakes select for it until the resend or a peer's packets going stale.
                stale = [t + LT_FRESH_S for _, t in self.from_peer.values() if now - t < LT_FRESH_S]
                self.peers_wake = min([self.peers_at + LT_PEERS_S] + stale)
        if now < self.next_report:
            return
        self.next_report = now + LT_REPORT_S
        dt = max(1e-3, now - self.win_t)
        w, self.win, self.win_t = self.win, collections.Counter(), now
        n, mn, med, p90 = lt_stats([r for t, r in self.hrtt if now - t < LT_SAMPLE_S])
        ms = (lambda x: None if x is None else x * 1000.0)
        rows = []
        for idx in self.cfg["peers"]:
            p = self.L._peer_by_idx(idx) if self.L else None
            o = self.offs.get(p.hid) if p is not None else None
            if o and now - o[2] < LT_FRESH_S:
                rows.append(bytes([idx]) + struct.pack(">HH", o[0], _u16(o[1])))
        self.helper_view = dict(up_Bps=w["rx"] / dt, down_Bps=w["tx"] / dt, up_pps=w["up_pkts"] / dt,
                                echoes_per_s=w["echoes"] / dt, peer_pkts_per_s=w["peer_pkts"] / dt,
                                ctl_up_Bps=w["ctl_rx"] / dt, ctl_down_Bps=w["ctl_tx"] / dt, bad=self.tot["bad"],
                                gaps=self.tot["gaps"], resends=self.tot["dups"], dropped_per_s=w["dropped"] / dt,
                                dropped=self.tot["dropped"], rtt_n=n, rtt_min=ms(mn),
                                rtt_med=ms(med), rtt_p90=ms(p90), reflected=self.reflected,
                                saturn_fps=None if self.fps is None else round(self.fps, 3),
                                saturn_fps_run=self._fps_run(now))
        h = self.helper_view
        self._ctl_out(LTC_HREPORT, struct.pack(">HHHHHHHHH", _u16(h["up_Bps"]), _u16(h["down_Bps"]), _u16(h["bad"]),
                                               _u16(h["gaps"]), _u16(h["resends"]), n, _u16(h["rtt_min"]),
                                               _u16(h["rtt_med"]), _u16(h["rtt_p90"])) +
                      bytes([len(rows)]) + b"".join(rows))
        log.info("link test, helper's numbers: round trip %s ms (min/med/p90, n %d: echo sent -> the Saturn's next "
                 "packet, less the fields it held it), from the Saturn %.0f B/s %.1f/s, to it %.0f B/s (%.1f echoes/s, "
                 "%.1f peer packets/s), control %.0f/%.0f B/s, bad %d, lost %d, resent %d, reflected for peers %d, "
                 "not sent (line full) %.1f/s, Saturn fields/s %s",
                 "/".join("-" if x is None else "%.0f" % x for x in (h["rtt_min"], h["rtt_med"], h["rtt_p90"])), n,
                 h["up_Bps"], h["up_pps"], h["down_Bps"], h["echoes_per_s"], h["peer_pkts_per_s"], h["ctl_up_Bps"],
                 h["ctl_down_Bps"], h["bad"], h["gaps"], h["resends"], self.reflected, h["dropped_per_s"],
                 "unknown" if self.fps is None else "%.3f" % self.fps)
        self._csv(dict(src="helper", connect=self.connect, rtt_n=n, rtt_min=h["rtt_min"], rtt_med=h["rtt_med"],
                       rtt_p90=h["rtt_p90"], rtt_unit="ms", up_Bps=h["up_Bps"], down_Bps=h["down_Bps"],
                       up_pps=h["up_pps"], down_pps=h["echoes_per_s"] + h["peer_pkts_per_s"], bad=h["bad"],
                       gaps=h["gaps"], resends=h["resends"], ctl_up_Bps=h["ctl_up_Bps"],
                       ctl_down_Bps=h["ctl_down_Bps"], peers="reflected %d" % self.reflected))

    def _fps_run(self, now):
        """The Saturn's video fields per second of our clock since its first REPORT (the drift's referent)."""
        if self.fps_first is None or self.fps_mark is None or self.fps_mark[0] - self.fps_first[0] < 10.0:
            return None
        return round(((self.fps_mark[1] - self.fps_first[1]) & 0xFFFFFFFF) / (self.fps_mark[0] - self.fps_first[0]), 3)

    # -- the log file and the page --

    def _csv(self, row):
        if not self.log_path:
            return
        c = self.cfg
        base = dict(utc=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".%03dZ" % (int(time.time() * 1000) % 1000),
                    size=c["size"], rate=LT_RATES[c["rate"]] if c["rate"] < len(LT_RATES) else c["rate"],
                    dir=LT_DIRS[c["dir"]] if c["dir"] < len(LT_DIRS) else c["dir"],
                    mode="free" if not c["mode"] else "lockstep %d" % LT_DELAYS[min(c["mode"], len(LT_DELAYS)) - 1],
                    players=len(c["peers"]))
        base.update({k: v for k, v in row.items() if v is not None})
        try:
            if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > LT_LOG_MAX:
                os.replace(self.log_path, self.log_path + ".1")
            new = not os.path.exists(self.log_path)
            with open(self.log_path, "a") as f:
                if new:
                    f.write(",".join(LT_CSV) + "\n")
                f.write(",".join(self._cell(base.get(k, "")) for k in LT_CSV) + "\n")
        except OSError as e:
            log.warning("link test log %s: %s", self.log_path, e)
            self.log_path = None

    @staticmethod
    def _cell(v):
        if isinstance(v, float):
            v = "%.1f" % v
        v = str(v)
        return '"%s"' % v.replace('"', "'") if any(ch in v for ch in ',"\n') else v

    def view(self):
        """The page's link test section, or None before any has run."""
        if not self.seen:
            return None
        now = self.clock()
        c = self.cfg
        players = []
        for p in self._linked():
            got = self.from_peer.get(p.hid)
            kind = got[0] if got and now - got[1] < LT_FRESH_S else 0
            players.append(dict(id=p.hid.hex(), name=p.name or "?", idx=p.idx, linked=p.state == "linked",
                                selected=p.idx in c["peers"], kind=("", "Saturn", "helper echo")[kind]))
        sat = dict(self.sat) if self.sat else None
        if sat:
            sat["peers"] = [dict(r, rtt=self.peer_rtt(r, self.offs.get(self._hid(r["idx"])))) for r in sat["peers"]]
            sat["age"] = round(now - self.sat_t, 1)
            sat["ms_per_field"] = round(1000.0 / (sat["fps"] or 60), 2)
        return {"active": self.active, "seconds": round((self.ended or now) - self.since), "connect": self.connect or None,
                "dial": self.dial or None, "cfg": dict(c, rate_text=LT_RATES[c["rate"]] if c["rate"] < len(LT_RATES)
                                                     else "?", text=self.cfg_text()),
                "options": {"sizes": [6, 8, 16, 32, 64, 128, 256, 512, 1024], "rates": list(LT_RATES),
                            "dirs": list(LT_DIRS), "modes": ["free"] + ["lockstep %d" % d for d in LT_DELAYS],
                            "ec": list(LT_EC), "comp": list(LT_COMP), "mod": list(LT_MOD), "rep": list(LT_REP)},
                "players": players, "saturn": sat, "helper": self.helper_view, "sweep": self.sweep[-40:],
                "log": self.log_path}

    def set_from_page(self, req):
        """(HTTP status, reply): knobs from the page, sent to the Saturn as SET; it applies them and its CFG follows."""
        if not self.active:
            return 409, {"ok": False, "error": "No link test is running on your Saturn."}
        c = dict(self.cfg)
        try:
            for k, top in (("run", 1), ("rate", len(LT_RATES) - 1), ("dir", 2), ("mode", len(LT_DELAYS)),
                           ("ec", len(LT_EC) - 1), ("comp", len(LT_COMP) - 1), ("mod", len(LT_MOD) - 1),
                           ("rep", len(LT_REP) - 1)):
                if k in req:
                    v = int(req[k])
                    if not 0 <= v <= top:
                        raise ValueError(k)
                    c[k] = v
            if "size" in req:
                c["size"] = int(req["size"])
                if not 6 <= c["size"] <= LT_MAX:
                    raise ValueError("size")
            if "toggle" in req:
                hid = bytes.fromhex(req["toggle"])
                p = self.L.peers.get(hid) if self.L else None
                if p is None:
                    raise ValueError("player")
                c["peers"] = [i for i in c["peers"] if i != p.idx] if p.idx in c["peers"] else c["peers"] + [p.idx]
            action = LT_ACTIONS.get(req.get("action"), 0) if req.get("action") else 0
            if req.get("action") and not action:
                raise ValueError("action")
            if req.get("action") == "redial_defaults":
                c.update(ec=0, comp=0, mod=0, rep=0)
        except (KeyError, ValueError, TypeError):
            return 400, {"ok": False, "error": "Bad request."}
        body = bytes([action]) + struct.pack(">BHBBBBBBBB", c["run"], c["size"], c["rate"], c["dir"], c["mode"],
                                             c["ec"], c["comp"], c["mod"], c["rep"], len(c["peers"])) + \
            bytes(c["peers"][:MAX_PEERS])
        if not self._ctl_out(LTC_SET, body):
            return 409, {"ok": False, "error": "The Saturn's call is not taking it."}
        self.cfg = c                    # the Saturn's CFG confirms it a round trip later; the next action builds on this
        log.info("link test: the page asks %s%s", json.dumps({k: v for k, v in req.items() if k != "op"}),
                 " (applied by the Saturn; its CFG follows)")
        return 200, {"ok": True}


# ---- notes: a line of text from a player's page to its room, or to the lobby (notes/design.md, Notes) ----

NOTE_MAX = 80
NOTE_KEEP = 20
NOTE_BURST, NOTE_RATE = 5, 1.0      # per sender: a burst of 5, then one a second; the rest are dropped and counted
NOTE_COPIES = 2                     # each note goes twice (the link does not resend); the receiver drops the copy
NOTE_SEEN = 64


def note_text(s):
    return "".join(c if " " <= c <= "~" else "?" for c in s).strip()


class Notes:
    def __init__(self, links):
        self.L = links
        self.seq = struct.unpack(">I", os.urandom(4))[0]    # a restarted helper's notes are not taken for copies
        self.ring = collections.deque(maxlen=NOTE_KEEP)
        self.n = 0
        self.buckets = {}               # helper id -> (tokens, when)
        self.seen = {}                  # helper id -> its last NOTE_SEEN sequence numbers
        self.dropped = self.copies = 0

    def _allow(self, hid, now):
        tokens, t = self.buckets.get(hid, (NOTE_BURST, now))
        tokens = min(NOTE_BURST, tokens + (now - t) * NOTE_RATE)
        ok = tokens >= 1
        self.buckets[hid] = (tokens - 1 if ok else tokens, now)
        return ok

    def _keep(self, hid, text, room):
        self.n += 1
        self.ring.append({"n": self.n, "t": int(self.L.wall()), "id": hid.hex(), "from": self.L.rooms.name_of(hid),
                          "me": hid == self.L.hid, "room": room, "text": text})

    def recipients(self):
        """(peers, room): our room's other members when we are in one, else every linked peer the lobby shows."""
        L, R = self.L, self.L.rooms
        r = R.room()
        if r is not None:
            return [L.peers[h] for h in r.members if h != L.hid and h in L.peers and R._linked(h)], True
        return [p for p in L.shown() if p.state == "linked" and p.sess is not None], False

    def from_page(self, req):
        text = req.get("text")
        if not isinstance(text, str) or not note_text(text):
            return 400, {"ok": False, "error": "Write a note first."}
        text = note_text(text)
        if len(text) > NOTE_MAX:
            return 400, {"ok": False, "error": "A note is at most %d characters." % NOTE_MAX}
        L = self.L
        L.touch()
        to, room = self.recipients()
        if not to:
            return 409, {"ok": False, "error": "Nobody to send it to."}
        if not self._allow(L.hid, L.clock()):
            return 409, {"ok": False, "error": "Too many notes: wait a second."}
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        body = struct.pack(">IB", self.seq, 1 if room else 0) + _pack_str(text, NOTE_MAX)
        for _ in range(NOTE_COPIES):
            for p in to:
                L._send(D_NOTE, body, p)
        self._keep(L.hid, text, room)
        log.info("note to %s: %s", ", ".join(p.name or p.label() for p in to), text)
        return 200, {"ok": True, "arg": len(to)}

    def on_datagram(self, p, body):
        if len(body) < 6:
            return
        seq, scope = struct.unpack(">IB", body[:5])
        raw, _ = _lenstr(body, 5, NOTE_MAX)
        if raw is None:
            return
        seen = self.seen.setdefault(p.hid, collections.deque(maxlen=NOTE_SEEN))
        if seq in seen:
            self.copies += 1
            return
        seen.append(seq)
        if not self._allow(p.hid, self.L.clock()):
            self.dropped += 1
            log.debug("note from %s dropped: too many", p.label())
            return
        text = note_text(_ascii(raw))
        if text:
            self._keep(p.hid, text, bool(scope & 1))
            log.info("note from %s: %s", self.L.rooms.name_of(p.hid), text)

    def view(self):
        return {"notes": list(self.ring), "notes_dropped": self.dropped}


LTD_LAB_SYNC = 0x10         # lab_mode.py's JSON kind of D_LT; a helper without --lab ignores D_LT kinds >= 0x10
AGENT_NOTE_MAX = 1024       # bytes of UTF-8
AGENT_NOTE_RESEND_S, AGENT_NOTE_TRIES = 1.0, 10
AGENT_NOTE_WATCH_S = 1.0
AGENT_NOTE_SEEN = 256
AGENT_NOTE_BURST, AGENT_NOTE_RATE = 20, 2.0     # per sender; a note over it is not acked, so it comes again
AGENT_NOTE_IN, AGENT_NOTE_OUT = "note.in", "note.out"


def agent_note_text(s):
    """s with control characters as spaces, or None: empty, not text, or over AGENT_NOTE_MAX bytes."""
    if not isinstance(s, str):
        return None
    s = "".join(" " if unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") else c for c in s).strip()
    return s if s and len(s.encode("utf-8")) <= AGENT_NOTE_MAX else None


class AgentNotes:
    """Text between the agents driving two helpers: `ctl note TEXT` or a line appended to note.out goes to the lab
    peer (else every linked peer) as an LTD_LAB_SYNC {"op": "note"}, resent until acked; one received is appended to
    note.in and acked."""

    def __init__(self, links, state_dir, lab=lambda: None):
        self.L, self.lab, self.clock = links, lab, links.clock
        self.in_path = os.path.join(state_dir, AGENT_NOTE_IN)
        self.out_path = os.path.join(state_dir, AGENT_NOTE_OUT)
        self.id = struct.unpack(">I", os.urandom(4))[0]     # a restarted helper's ids are not taken for copies
        self.pending = collections.OrderedDict()            # id -> {"m", "to": {hid: tries}, "t": next send}
        self.seen, self.buckets = {}, {}
        self.watch_t = self.clock()
        try:
            st = os.stat(self.out_path)
            self.out_pos, self.out_ino = st.st_size, st.st_ino     # what was there before we started is not sent
        except OSError:
            self.out_pos, self.out_ino = 0, None
        self.out_tail = b""

    def recipients(self):
        lab = self.lab()
        p = lab.peer() if lab is not None else None
        if p is not None:
            return [p]
        return [p for p in self.L.peers.values() if p.state == "linked" and p.sess is not None]

    def me(self):
        lab = self.lab()
        name = self.L.local.get("name") or self.L.hid.hex()[:8]
        return name + ("/" + lab.label if lab is not None and getattr(lab, "label", None) else "")

    def send(self, text):
        """(True, what was sent) or (False, why not); it goes out from tick()."""
        t = agent_note_text(text)
        if t is None:
            return False, "a note is 1-%d bytes of UTF-8 text" % AGENT_NOTE_MAX
        to = self.recipients()
        if not to:
            return False, "no linked helper to send it to"
        self.id = (self.id + 1) & 0xFFFFFFFF
        m = {"op": "note", "id": self.id, "from": self.me(), "text": t}
        self.pending[self.id] = {"m": m, "to": dict((p.hid, 0) for p in to), "t": self.clock()}
        names = ", ".join(p.name or p.label() for p in to)
        log.info("note %d to %s: %s", self.id, names, t)
        return True, "note %d to %s" % (self.id, names)

    def _send(self, p, m):
        self.L._send(D_LT, bytes([LTD_LAB_SYNC]) + json.dumps(m, ensure_ascii=False).encode("utf-8"), p)

    def tick(self):
        now = self.clock()
        if now >= self.watch_t + AGENT_NOTE_WATCH_S:
            self.watch_t = now
            self._watch()
        for nid, n in list(self.pending.items()):
            if now < n["t"]:
                continue
            n["t"] = now + AGENT_NOTE_RESEND_S
            for hid, tries in list(n["to"].items()):
                p = self.L.peers.get(hid)
                if tries >= AGENT_NOTE_TRIES:
                    log.warning("note %d: no ack from %s after %d tries", nid, p.label() if p else hid.hex(), tries)
                    del n["to"][hid]
                    continue
                n["to"][hid] = tries + 1
                if p is not None and p.state == "linked":
                    self._send(p, n["m"])
            if not n["to"]:
                del self.pending[nid]

    def next_due(self):
        due = [self.watch_t + AGENT_NOTE_WATCH_S] + [n["t"] for n in self.pending.values()]
        return max(0.0, min(due) - self.clock())

    def _watch(self):
        try:
            st = os.stat(self.out_path)
        except OSError:
            self.out_pos, self.out_ino, self.out_tail = 0, None, b""
            return
        if st.st_ino != self.out_ino or st.st_size < self.out_pos:     # a new or truncated file: from its start
            self.out_pos, self.out_ino, self.out_tail = 0, st.st_ino, b""
        if st.st_size == self.out_pos:
            return
        try:
            with open(self.out_path, "rb") as f:
                f.seek(self.out_pos)
                data = f.read(64 * AGENT_NOTE_MAX)
        except OSError as e:
            log.warning("note.out: %s", e)
            return
        self.out_pos += len(data)
        lines = (self.out_tail + data).split(b"\n")
        self.out_tail = lines.pop()[:4 * AGENT_NOTE_MAX]
        for raw in lines:
            text = raw.decode("utf-8", "replace")
            if text.strip():
                ok, what = self.send(text)
                if not ok:
                    log.warning("note.out: %s: %r not sent", what, text[:80])

    def _allow(self, hid, now):
        tokens, t = self.buckets.get(hid, (AGENT_NOTE_BURST, now))
        tokens = min(AGENT_NOTE_BURST, tokens + (now - t) * AGENT_NOTE_RATE)
        ok = tokens >= 1
        self.buckets[hid] = (tokens - 1 if ok else tokens, now)
        return ok

    def on_datagram(self, p, body):
        """True if body was a note or its ack (LinkTest's D_LT kinds >= 0x10, before the lab's)."""
        if body[:1] != bytes([LTD_LAB_SYNC]) or b'"note' not in body:
            return False
        try:
            m = json.loads(body[1:].decode("utf-8"))
        except ValueError:
            return False
        if not isinstance(m, dict) or m.get("op") not in ("note", "note_ack"):
            return False
        nid = m.get("id")
        if not isinstance(nid, int) or isinstance(nid, bool):
            return True
        if m["op"] == "note_ack":
            n = self.pending.get(nid)
            if n is not None and n["to"].pop(p.hid, None) is not None:
                log.info("note %d acked by %s", nid, p.name or p.label())
                if not n["to"]:
                    del self.pending[nid]
            return True
        text = agent_note_text(m.get("text"))
        if text is None:
            return True
        seen = self.seen.setdefault(p.hid, collections.deque(maxlen=AGENT_NOTE_SEEN))
        if nid not in seen:
            if not self._allow(p.hid, self.clock()):
                return True
            frm = re.sub(r"\s+", "_", agent_note_text(m.get("from")) or "") or p.name or p.hid.hex()[:8]
            line = "%s %s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.L.wall())), frm, text)
            try:
                with open(self.in_path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as e:
                log.warning("note from %s not kept: %s", frm, e)
                return True             # not acked: it comes again
            seen.append(nid)
            log.info("note from %s: %s", frm, text)
        self._send(p, {"op": "note_ack", "id": nid})
        return True


class Helper:
    """Control-mode answers; one instance outlives every local call."""

    KNOWN = (T_SET_NAME, T_MY_GAME, T_POLL, T_BYE, T_TITLE_Q, T_FIND, T_CANCEL_FIND, T_DROP, T_READY, T_UNREADY, T_GO,
             T_GAMES_Q, T_PICK, T_ASK, T_ANSWER, T_ONLINE, T_MY_GAMES, T_LOADING, T_ROOMS_Q, T_ROOM_Q, T_ROOM_DO,
             T_SAVE_PUT, T_SAVE_Q, T_LT_GO)

    def __init__(self, player_file, links=None, shelf=None, launcher=None, clock=None, lobby_return=True, lt_log=None):
        self.player = PlayerFile(player_file)
        self.lobby_return = lobby_return
        self.launch_lobby = 0           # the game whose end the pending load_core (the lobby disc's) follows
        self.lobby_loading = False      # that load_core went out: the lobby disc is coming (until its HELLO)
        self.in_hello = False
        self.links = links
        self.shelf = shelf or GameShelf(folders=[])
        self.launcher = launcher
        self.clock = clock or (links.clock if links else time.monotonic)
        self.game = 0
        self.title = ""
        self.pick = 0
        self.pick_until = None
        self.launch_at = self.launch_until = None
        self.launch_waited = False
        self.saturn_ver = self.saturn_caps = 0
        self.client_games = None        # {id: title} from MY_GAMES: used instead of the online folders
        self.client_part = {}
        self.load = None                # (game, LOAD_ why): a LOAD answers the next POLL
        self.loading_until = self.loading_s = None
        self.loaded_t = None            # the pending start (want_t) our Saturn last said LOADING for
        self.sat_menu = False           # a Satiator menu (HELLO game 0, caps LOADS_DISCS) launched our Saturn's disc
        self.menu_title = ""            # the HELLO title of our Saturn's last program (game 0); a game's HELLO keeps it
        self.return_sent = False        # this return to the room's LOAD of LOBBY_PICK was taken (LOADING)
        self.away_since = self.clock()
        self.list_key, self.list_gen = None, random.randrange(256)
        self.list_gens = Generations()
        self.lt = LinkTest(links, self.clock, lt_log)
        self.lab = None  # lab mode hook (helper/lab_mode.py): lab_mode.attach sets it
        self.debug_caps = 0             # --debug-remote: CAP_DEBUG in WELCOME
        self.agent_notes = None         # attach_agent_notes: note.in / note.out beside the state file
        self.keep_line = False          # --keep-line: CAP_KEEP_LINE in WELCOME
        if links:
            links.lt = self.lt
            links.on_want = self._partner_pick
            links.rooms.on_start = lambda game: self._partner_pick(game, "the room's start")
            links.rooms.on_unstart = self._unstart
            links.rooms.title_of = lambda game: dict(self.mine()[0]).get(game, "")
            links.on_game_over = self._game_over
            links.hook_reset = self._hook_resets
            links.leave_to_room = self._leave_to_room
            links.start_cancelled = self._start_cancelled
            links.retry_boot = self._retry_boot
            links.games_source = self.games_source
            links.set_local(name=self.player.load())

    def attach_agent_notes(self, state_dir):
        if self.links:
            self.agent_notes = self.lt.agent_notes = AgentNotes(self.links, state_dir, lambda: self.lab)
        return self.agent_notes

    def set_presence(self, present):
        if present:
            self.away_since = None
        elif self.away_since is None:
            self.away_since = self.clock()
        if self.links:
            self.links.set_present(present)

    def mine(self):
        """([(id, title)], plain): the client's MY_GAMES list when it sent one, else the online folders'."""
        if self.client_games is not None:
            return sorted(self.client_games.items(), key=lambda kv: (kv[1], kv[0])), False
        return self.shelf.listing(), self.shelf.plain()

    def games_source(self):
        listing, plain = self.mine()
        key = (self.client_games is not None, plain, tuple(listing))
        if key != self.list_key:
            self.list_key, self.list_gen = key, (self.list_gen + 1) & 0xFF
        return self.list_gen, listing, plain

    def _games_busy(self):
        return self.client_games is None and self.shelf.busy

    def _partner_pick(self, game, what="partner's pick"):
        """The partner picked game (or our room started it): load it here when we can (a MiSTer with the disc), else
        our player puts it in."""
        L = self.links
        if game == self.game and (L is None or (L.present and L.local["where"] == W_SWITCHBOARD)):
            if self.launch_at is not None and self.launch_lobby:
                self.launch_at, self.launch_lobby = None, 0     # the start is for this disc: no lobby reload
                log.info("%s %08X: this disc; the lobby reload is off", what, game)
            return
        if self.saturn_caps & CAP_LOADS_DISCS:
            if self.client_games is not None and game not in self.client_games:
                log.info("%s %08X: not in the list our Saturn sent", what, game)
                return
            self.load = (game, LOAD_PARTNER)
            log.info("%s %08X: our Saturn is told to load it", what, game)
            return
        g = self.shelf.find(game) if self.client_games is None else None
        if self._load_here(g, game, what):
            self.links.want_launch = True
        elif not (g and self.launcher and self.launcher.available()):
            log.info("%s %08X: %s", what, game, "not in our online folder" if not g else "the player swaps the disc")

    def _load_here(self, g, game, what):
        """A MiSTer with game's disc (g, its shelf entry) loads it: load_core shortly. False: it cannot."""
        if not (g and self.launcher and self.launcher.available()):
            return False
        try:
            self.launcher.write_mgl(self.shelf.mgl_path(g["cue"]))
        except OSError as e:
            log.warning("%s %08X: cannot write %s: %s", what, game, self.launcher.mgl, e)
            return False
        self.launch_lobby = 0
        self.launch_at = self.clock() + LAUNCH_DELAY_S
        self.launch_until, self.launch_waited = self.launch_at + LAUNCH_WAIT_S, False
        log.info("%s %08X %s: loading %s", what, game, g["title"], self.shelf.mgl_path(g["cue"]))
        return True

    def _retry_boot(self, game):
        """Our Saturn's game never ran after GO: load its disc again. Returns how, or None (nothing here can)."""
        if self._load_here(self.shelf.find(game) if self.client_games is None else None, game, "boot retry"):
            return "load_core"
        if self.saturn_caps & CAP_LOADS_DISCS or self.sat_menu:
            return "LOAD once its switchboard calls back"
        return None

    def _unstart(self, game):
        """The room's start for game ended before it began here: a load not sent yet stays unsent."""
        if self.launch_at is not None and not self.launch_lobby:
            self.launch_at = None
            log.info("start of %08X ended: its load is cancelled", game)
        if self.load and self.load[0] == game:
            self.load = None
        if self.links:
            self.links.want_launch = False

    def _game_over(self, game, why):
        """The game our Saturn was in ended (its switchboard came back, or the others left): on a MiSTer, load the
        lobby disc. Only while this Saturn is on the call in that game, so another core or disc is never replaced."""
        if not (self.lobby_return and game and game == self.game and self.shelf.lobby and self.launcher and
                self.launcher.available() and (self.in_hello or self.away_since is None)):
            return
        if self.lab:  # lab mode hook (helper/lab_mode.py): the lab loads its own discs (SBLINK after a game step)
            log.info("game %08X over (%s): lab mode, so no lobby disc", game, why)
            return
        if self.in_hello and self.saturn_caps & CAP_ROOMS:
            log.info("game %08X over (%s): its switchboard is the lobby panel; no reload", game, why)
            return
        path = self.shelf.mgl_path(self.shelf.lobby)
        try:
            self.launcher.write_mgl(path)
        except OSError as e:
            log.warning("game over: cannot write %s: %s", self.launcher.mgl, e)
            return
        self.launch_at = self.clock() + LOBBY_RETURN_S
        self.launch_until, self.launch_waited, self.launch_lobby = self.launch_at + LAUNCH_WAIT_S, False, game
        log.info("game %08X over (%s): back to the lobby disc %s in %.0f s", game, why, path, LOBBY_RETURN_S)

    def _leave_to_room(self):
        """Our Saturn leaves its game for the room: a MiSTer with the lobby disc loads it (True); else its hook resets
        the console, and a Satiator's switchboard is then sent back to the menu (HELLO)."""
        self.return_sent = False
        if not (self.client_games is None and self.lobby_disc_here()):
            return False
        path = self.shelf.mgl_path(self.shelf.lobby)
        try:
            self.launcher.write_mgl(path)
        except OSError as e:
            log.warning("back to the room: cannot write %s: %s", self.launcher.mgl, e)
            return False
        self.launch_at = self.clock() + LAUNCH_DELAY_S
        self.launch_until, self.launch_waited, self.launch_lobby = self.launch_at + LAUNCH_WAIT_S, False, self.game or 1
        log.info("back to the room: loading the lobby disc %s", path)
        return True

    def _start_cancelled(self, game, why):
        """A room's start ended before our Saturn's GO (its window, the host, START_EXPIRE_S): a Saturn already on that
        game's disc goes back to the room as after its game (#20), not left in its switchboard: a MiSTer loads the lobby
        disc; a Satiator's switchboard gets LOAD of the menu on its next POLL, or after HELLO when its late GO is
        refused."""
        L = self.links
        if not (game and game == self.game and L.local["where"] == W_SWITCHBOARD):
            return
        if self._leave_to_room():
            L.set_returning(True)
        elif self.saturn_caps & CAP_MENU_RETURN and (self.sat_menu or self.saturn_caps & CAP_LOADS_DISCS):
            L.set_returning(True)
            self.load = (LOBBY_PICK, LOAD_RETURN)
            log.info("start of %08X ended before our Saturn's GO (%s): its switchboard returns to the menu (LOAD)",
                     game, why)
        else:
            log.info("start of %08X ended before our Saturn's GO (%s): nothing here can send it back to the room",
                     game, why)

    def _hook_resets(self, game):
        """A switch to game: our Saturn's game hook resets the console, unless this helper loads game itself."""
        return not (self.client_games is None and self.launcher and self.launcher.available() and
                    self.shelf.find(game))

    def manual_step(self):
        """What our player must do by hand for the room's start, or None: a console that cannot load discs."""
        L = self.links
        if not L or not L.want or L.want == self.game and L.local["where"] == W_SWITCHBOARD:
            return None
        if self.launcher and self.launcher.available() and self.client_games is None and self.shelf.find(L.want):
            return None
        r = L.rooms.room()
        title = (r.title if r is not None and r.game == L.want else "") or L.rooms.title_of(L.want) or \
            L.title_for(L.want) or "%08X" % L.want
        in_game = L.reset_needed or (L.local["where"] == W_PLAYING and not (L.ls is not None and L.ls.active))
        if L.want == self.game:
            return "Press Reset on your Saturn to restart %s" % title
        if in_game:
            return "Press Reset on your Saturn" + ("" if self.saturn_caps & CAP_LOADS_DISCS else
                                                   ", then put in %s" % title)
        return None if self.saturn_caps & CAP_LOADS_DISCS else "Put in %s" % title

    def room_rows(self):
        """GAMES rows in our room: every game we or a member list, 01 we have it, 02 another member has it, 04 every
        member has it; ours first, then the rest."""
        R = self.links.rooms
        r = R.room()
        listing, plain = self.mine()
        titles = dict(listing)
        for h in r.members:
            p = self.links.peers.get(h)
            if p is not None and p.games:
                for g, t in p.games.items():
                    titles.setdefault(g, t)
        rows = []
        for g, t in titles.items():
            fl = GAME_HERE if plain or g in dict(listing) else 0
            fl |= GAME_THEIRS if any(h != self.links.hid and R.has_game(h, g) for h in r.members) else 0
            fl |= GAME_PLAYABLE if all(R.has_game(h, g) for h in r.members) else 0
            rows.append((g, fl, t))
        rows.sort(key=lambda x: (not x[1] & GAME_HERE, not x[1] & GAME_PLAYABLE, x[2], x[0]))
        return rows

    def pick_list(self):
        """(rows, gen) for GAMES to a lobby Saturn: in a room, the room's (room_rows); with a partner, the pair's list,
        playable first."""
        if self.links and self.links.rooms.room() is not None:
            rows = self.room_rows()
            return rows, self.list_gens("pick", (0x100, rows))
        p = self.links.partner_peer() if self.links else None
        listing, plain = self.mine()
        if p is None:
            rows = [(gid, GAME_HERE | GAME_PLAYABLE, t) for gid, t in listing]
        else:
            mine = None if plain else dict(listing)
            theirs = None if p.lflags & L_PLAIN or p.members is None else (p.games if p.games is not None else {})
            rows = pick_rows(mine, theirs)
        return rows, self.list_gens("pick", (p.idx if p else 0, rows))

    def _set_pick(self, game, hold=PICK_S):
        self.pick = game
        self.pick_until = self.clock() + hold if game else None
        if self.links:
            self.links.set_local(pick=game)

    def next_due(self):
        due = [t for t in (self.launch_at, self.pick_until, self.loading_until) if t is not None]
        lt = self.lt.next_due()
        if lt is not None:
            due.append(self.clock() + lt)
        lab = self.lab.next_due() if self.lab else None  # lab mode hook (helper/lab_mode.py)
        if lab is not None:
            due.append(self.clock() + lab)
        if self.agent_notes:
            due.append(self.clock() + self.agent_notes.next_due())
        return max(0.0, min(due) - self.clock()) if due else None

    def tick(self):
        now = self.clock()
        self.lt.tick()
        if self.lab:  # lab mode hook (helper/lab_mode.py)
            self.lab.tick()
        if self.agent_notes:
            self.agent_notes.tick()
        if self.launch_at is not None and now >= self.launch_at:
            self._launch(now)
        if self.pick_until is not None and now >= self.pick_until:
            log.info("pick %08X expired: no HELLO from that disc", self.pick)
            self._set_pick(0)
        if self.loading_until is not None and now >= self.loading_until:
            log.info("LOADING lapsed: no HELLO in %.0f s", self.loading_s)
            self.loading_until = None
            self.lobby_loading = False
            if self.links:
                self.links.loading = self.links.want_launch = False
                self.links._info_all()

    def _launch(self, now):
        """Send the pending load_core, or wait while Main restarts (a core loading, MiSTer_cmd without a reader)."""
        why = "a core is still loading" if self.launcher.loading() else None
        if why is None:
            try:
                self.launcher.load()
                log.info("load_core %s sent to %s", self.launcher.mgl, self.launcher.cmd)
                self.launch_at = None
                if self.launch_lobby:
                    self.launch_lobby = 0
                    self.lobby_loading = True
                    self.loading_until, self.loading_s = now + PICK_S, PICK_S
                elif self.links:
                    self.links.loading = True
                    self.links._info_all()
                return
            except OSError as e:
                if e.errno != errno.ENXIO:
                    log.warning("cannot load the disc: %s: %s", self.launcher.cmd, e)
                    self.launch_at = None
                    return
                why = "%s has no reader" % self.launcher.cmd
        if now >= self.launch_until:
            log.warning("cannot load the disc: %s after %.0f s", why, LAUNCH_WAIT_S)
            self.launch_at = None
            return
        if not self.launch_waited:
            log.info("load_core waits: %s", why)
            self.launch_waited = True
        self.launch_at = now + LAUNCH_RETRY_S

    def lobby_disc_here(self):
        return bool(self.shelf.lobby and self.launcher and self.launcher.available())

    def _back_to_lobby(self, seq):
        if not self.lobby_disc_here():
            return self._error(seq, E_LAUNCH)
        path = self.shelf.mgl_path(self.shelf.lobby)
        try:
            self.launcher.write_mgl(path)
        except OSError as e:
            log.warning("back to the lobby: cannot write %s: %s", self.launcher.mgl, e)
            return self._error(seq, E_LAUNCH)
        self.launch_at = self.clock() + LAUNCH_DELAY_S
        self.launch_until, self.launch_waited, self.launch_lobby = self.launch_at + LAUNCH_WAIT_S, False, self.game or 1
        self._set_pick(0)
        log.info("PICK the lobby: loading %s", path)
        return encode(T_OK, seq, bytes([0, PICK_LOADING]))

    def _pick(self, seq, body):
        if len(body) < 4:
            return self._error(seq, E_BAD_BODY)
        game = struct.unpack(">I", body[:4])[0]
        if game == LOBBY_PICK:
            return self._back_to_lobby(seq)
        partner = self.links.partner_peer() if self.links else None
        if partner is not None and self.saturn_ver >= LOBBY_SATURN_VERSION:
            rows, _ = self.pick_list()
            row = next((r for r in rows if r[0] == game), None)
            if row is not None and not row[1] & GAME_PLAYABLE:
                return self._error(seq, E_NOT_PLAYABLE, row[1])
            err = self.links.pick_want(game)
            if err:
                return self._error(seq, err)
            if game == self.game:
                self._set_pick(0)
                log.info("PICK %08X: this disc; starting it with %s", game, partner.label())
                return encode(T_OK, seq, bytes([0, PICK_THIS_DISC]))
        elif game == self.game:
            self._set_pick(0)
            return self._ok(seq)
        if self.saturn_caps & CAP_LOADS_DISCS:
            self.launch_at, self.launch_lobby = None, 0
            self.load = (game, LOAD_OWN)
            self._set_pick(game)
            log.info("PICK %08X: our Saturn loads it", game)
            return encode(T_OK, seq, bytes([0, PICK_LOAD_IT]))
        g = self.shelf.find(game) if self.client_games is None else None
        launch = bool(g and self.launcher and self.launcher.available())
        if launch:
            path = self.shelf.mgl_path(g["cue"])
            try:
                self.launcher.write_mgl(path)
            except OSError as e:
                log.warning("PICK %08X: cannot write %s: %s", game, self.launcher.mgl, e)
                return self._error(seq, E_LAUNCH)
            self.launch_lobby = 0
            self.launch_at = self.clock() + LAUNCH_DELAY_S
            self.launch_until, self.launch_waited = self.launch_at + LAUNCH_WAIT_S, False
            if self.links and self.links.want == game:
                self.links.want_launch = True
        self._set_pick(game)
        log.info("PICK %08X %s%s", game, g["title"] if g else "(not in the games folder)",
                 "; loading %s" % self.shelf.mgl_path(g["cue"]) if launch else "; the player swaps the disc")
        return encode(T_OK, seq, bytes([0, PICK_LOADING if launch else PICK_PUT_IN]))

    def new_call(self):
        return {"hello": False, "ver": 0, "caps": 0}

    def _pending(self):
        """(game, partner name) of a start the partner and we agreed on, waiting for both discs, or None."""
        L = self.links
        p = L.partner_peer() if L else None
        if L and L.ls and not (p is not None and L.want):
            return L.ls.pending_start(self.game)
        return (L.want, p.name) if p is not None and L.want else None

    def call_ended(self, call):
        self.lt.end("local call ended")
        if call.get("hello"):
            self.saturn_caps, self.load = 0, None
        if self.links and self.links.ls and not self.links.ls.reattach() and self.links.ls.active:
            self.links.ls.end("local call ended")
        pt = self.links.patch if self.links else None
        if pt and pt.active and (call.get("hello") or call.get("resumed")):
            self.links.hold_patch("local call ended")
            return
        if self.links and call.get("hello"):
            self.links.end_patch("local call ended")
            self.links.clear_ready("local call ended", forget=call.get("ver", 0) < LOBBY_SATURN_VERSION)
            self.links.set_local(where=W_AWAY, partner=NO_HID)

    def _load_body(self):
        """LOAD for a client that mounts images itself, while its pick or the partner's still stands, else None."""
        if not self.load:
            return None
        game, why = self.load
        if why == LOAD_RETURN:
            return struct.pack(">IB", game, why) + _pack_str("", TITLE_MAX) + _pack_str("", 12)
        L = self.links
        p = L.partner_peer() if L else None
        again = L is not None and L.ls is not None and L.ls.reloading() == game
        if not again and not ((L is not None and L.want == game) if p is not None or why == LOAD_PARTNER else
                              self.pick == game):
            self.load = None
            return None
        title = (self.client_games or {}).get(game) or (L.title_for(game) if L else "")
        return (struct.pack(">IB", game, why) + _pack_str(title, TITLE_MAX) +
                _pack_str(L.shown_name(p) if p is not None else "", 12))

    def _my_games(self, seq, body):
        if len(body) < 5:
            return self._error(seq, E_BAD_BODY)
        gen, flags, total, start, n = body[:5]
        if flags & MYG_CLEAR:
            if self.client_games is not None:
                log.info("MY_GAMES: cleared; the online folders' list again")
            self.client_games, self.client_part = None, {}
            return self._ok(seq)
        off, part = 5, []
        for _ in range(n):
            if off + 5 > len(body):
                return self._error(seq, E_BAD_BODY)
            gid = struct.unpack(">I", body[off:off + 4])[0]
            t, off = _lenstr(body, off + 4, TITLE_MAX)
            if t is None:
                return self._error(seq, E_BAD_BODY)
            part.append((gid, _ascii(t).upper()))
        if start + n > total:
            return self._error(seq, E_BAD_BODY)
        if self.client_part.get("gen") != gen:
            self.client_part = {"gen": gen}
        self.client_part[start] = part
        got = sum(len(v) for k, v in self.client_part.items() if k != "gen")
        if got >= total:
            self.client_games = {g: t for k, v in self.client_part.items() if k != "gen" for g, t in v if g}
            self.client_part = {}
            log.info("MY_GAMES: %d game%s from the Saturn%s", len(self.client_games),
                     "" if len(self.client_games) == 1 else "s",
                     "".join("\n  %08X %s" % kv for kv in sorted(self.client_games.items())))
        return encode(T_OK, seq, bytes([0, min(got, 255)]))

    def _loading(self, call, seq, body):
        if len(body) < 5:
            return self._error(seq, E_BAD_BODY)
        game, status = struct.unpack(">IB", body[:5])
        if self.load and self.load[0] == game:
            self.load = None
        L = self.links
        if game == LOBBY_PICK:
            if L:
                L.rooms.hold_news()
            self.return_sent = call["returning"] = True
            log.info("LOADING the menu: our Saturn goes back to the menu that launched its disc (%s)",
                     "it cannot" if status == LD_FAILED else "returning")
            return self._ok(seq)
        if status == LD_FAILED:
            log.info("LOADING %08X: the Saturn cannot load it", game)
            if L and L.want == game:
                L.drop_want("our Saturn cannot load it")
            if self.pick == game:
                self._set_pick(0)
            return self._ok(seq)
        log.info("LOADING %08X %s", game, (self.client_games or {}).get(game, ""))
        if L and L.want == game:
            self.loaded_t = L.want_t
        call["loading"] = True
        self.launch_at = None
        self.loading_until, self.loading_s = self.clock() + LOAD_HOLD_S, LOAD_HOLD_S
        if L:
            L.loading = True
            L.want_launch = bool(game) and L.want == game
        if game:
            self._set_pick(game, LOAD_HOLD_S)
        if L:
            L._info_all()
        return self._ok(seq)

    def _error(self, seq, code, arg=0):
        return encode(T_ERROR, seq, bytes([code, arg]))

    def _ok(self, seq):
        return encode(T_OK, seq, b"\x00\x00")

    def _set_game(self, body, off):
        if len(body) < off + 4:
            return False
        game = struct.unpack(">I", body[off:off + 4])[0]
        title, end = _lenstr(body, off + 4, TITLE_MAX)
        if title is None:
            return False
        self.game, self.title = game, _ascii(title)
        if self.links:
            self.links.set_local(game=self.game, title=self.title)
        return True

    def _hello_disc(self, body):
        """Our Saturn's disc ids (HELLO after the title; a disc before them sends none) and its file's here, given to
        the links for DiscCheck. Returns HELLO's log text."""
        _, end = _lenstr(body, 9, TITLE_MAX)
        sat = struct.unpack(">II", body[end:end + 8]) if end + 8 <= len(body) else (0, 0)
        g = self.shelf.find(self.game) if self.game else None
        here = tuple((g.get("disc") if g else None) or (0, 0))
        if self.game and self.links:
            self.links.set_disc(self.game, sat, here)
        if sat[0] and here[0] and sat != here:
            log.info("our Saturn's disc %08X build %08X is not the disc file's here (%08X %08X, %s)", sat[0], sat[1],
                     here[0], here[1], g["cue"])
        return "; disc %08X build %08X" % sat if sat[0] else ""

    def _save_put(self, call, seq, body):
        """SAVE_PUT total u16, off u16, piece: our Saturn's save for its disc, in order (total 0: it has none)."""
        if len(body) < 4:
            return self._error(seq, E_BAD_BODY)
        total, off = struct.unpack(">HH", body[:4])
        piece = body[4:]
        if total > SAVE_MAX or off + len(piece) > total:
            return self._error(seq, E_BAD_BODY)
        if off == 0:
            call["save_in"] = bytearray(total)
        buf = call.get("save_in")
        if buf is None or len(buf) != total:
            return self._error(seq, E_BAD_BODY)
        buf[off:off + len(piece)] = piece
        if self.links:
            self.links.save_t = self.links.clock()
        if off + len(piece) == total and self.links:
            L = self.links
            L.my_save, L.my_save_game, L.save_due = bytes(buf), self.game, False
            log.info("SAVE_PUT: our Saturn's save for %08X: %s", self.game,
                     "%d bytes" % total if total else "none")
        return self._ok(seq)

    def _save_q(self, seq, body):
        """SAVE? off u16 [piece u8] -> SAVE has u8 (0: no shared save in this session; SAVE_OWN: it is our Saturn's
        own, the host's, so its game writes it back), total u16, off u16, piece (SAVE_PIECE, or the size asked for up to
        SAVE_PIECE_MAX)."""
        if len(body) < 2:
            return self._error(seq, E_BAD_BODY)
        off = struct.unpack(">H", body[:2])[0]
        size = min(body[2], SAVE_PIECE_MAX) if len(body) >= 3 and body[2] else SAVE_PIECE
        if self.links:
            self.links.save_t = self.links.clock()
        ls = self.links.ls if self.links else None
        blob = ls.shared if ls is not None and ls.sid is not None and not ls.save_wait else None
        if blob is None:
            return encode(T_SAVE, seq, struct.pack(">BHH", 0, 0, 0))
        has = SAVE_OWN if ls.host else 1
        return encode(T_SAVE, seq, struct.pack(">BHH", has, len(blob), off) + blob[off:off + size])

    def handle(self, call, ftype, seq, body):
        """Reply bytes for one request, or None."""
        if self.links and self.links.ls:
            self.links.ls.saturn_spoke()
        if ftype == T_HELLO:
            if len(body) < 5:
                return self._error(seq, E_BAD_BODY)
            ver, caps = body[0], struct.unpack(">I", body[1:5])[0]
            if ver < MIN_SATURN_VERSION:
                log.info("HELLO from version %d refused (helper needs %d)", ver, MIN_SATURN_VERSION)
                return self._error(seq, E_VERSION, VERSION)
            prev = call.get("hello_game") if call["hello"] else None
            if not self._set_game(body, 5):
                return self._error(seq, E_BAD_BODY)
            # the disc's second HELLO only adds CAP_LOADS_DISCS (a Satiator found); any other repeat is a reset
            again = prev == self.game and not call["caps"] & CAP_LOADS_DISCS and caps == call["caps"] | CAP_LOADS_DISCS
            call.update(hello=True, ver=ver, caps=caps, hello_game=self.game)
            self.saturn_ver, self.saturn_caps = ver, caps
            if not self.game:
                self.sat_menu = bool(caps & CAP_LOADS_DISCS)
                self.menu_title = self.title    # a menu or a switchboard disc: the page's theme may follow it
            if self.client_games is not None and not caps & CAP_LOADS_DISCS and self.game and \
                    self.game not in self.client_games:
                log.info("the Saturn's game list dropped: %08X %r is not in it", self.game, self.title)
                self.client_games, self.client_part = None, {}
            if self.links:
                self.links.rooms_client = bool(caps & CAP_ROOMS)
                self.links.pings_client = bool(caps & CAP_PINGS) or self.title == AETHER_TITLE
                self.links.roster_client = bool(caps & CAP_ROSTER) and ver >= LOBBY_SATURN_VERSION
            was = call.pop("relay_game", 0)
            name = self.player.load()
            returning = self.launch_lobby if self.launch_at is not None else 0
            self.launch_at = self.load = self.loading_until = None
            self.launch_lobby, self.in_hello, self.lobby_loading = 0, True, False
            self._set_pick(0)
            self.shelf.refresh()
            if self.links:
                L = self.links
                # a Saturn nobody sits at (CAP_UNATTENDED: a test card driven remotely) is never idle; not CAP_DEBUG,
                # which every switchboard disc sends (sbc.h SB_CAPS)
                L.touch_counts = ver >= LOBBY_SATURN_VERSION and not caps & CAP_UNATTENDED
                L.touch()
                L.loading = L.want_launch = L.reset_needed = False
                if not again:
                    L.end_patch("re-attach")
                    if L.ls and not L.ls.reattach() and L.ls.active:
                        L.ls.end("our Saturn re-attached")
                    L.clear_ready("HELLO", forget=ver < LOBBY_SATURN_VERSION)
                L.my_save, L.save_due = None, bool(caps & CAP_SAVE)
                L.set_local(name=name, where=W_SWITCHBOARD, partner=NO_HID)
                L.set_present(True)
            if returning and not self.launch_lobby:
                self._game_over(returning, "its switchboard came back")
            self.in_hello = False
            L = self.links
            if caps & CAP_LOADS_DISCS and L and L.want and L.want != self.game and (L.rooms.cur or L.partner_peer()):
                if self.loaded_t == L.want_t:
                    log.info("pending start %08X: our Saturn said LOADING and came back on %08X; not loaded again",
                             L.want, self.game)
                else:
                    self.load = (L.want, LOAD_PARTNER)
                    log.info("pending start %08X: our Saturn loads it (LOAD on its next POLL)", L.want)
            reboot = L.ls.reloading() if L and L.ls else 0
            if caps & CAP_LOADS_DISCS and reboot and reboot != self.game and not L.ls.reload_sent:
                self.load, L.ls.reload_sent = (reboot, LOAD_PARTNER), True
                log.info("boot retry %08X: our Saturn loads it again (LOAD on its next POLL)", reboot)
            if L and L.returning and self.game and caps & CAP_MENU_RETURN and not self.return_sent and \
                    (self.sat_menu or caps & CAP_LOADS_DISCS):
                self.load = (LOBBY_PICK, LOAD_RETURN)
                log.info("back to the room: our Saturn's switchboard returns to the Satiator menu (LOAD)")
            if self.lab:  # lab mode hook (helper/lab_mode.py): a game step answers the front with T_LOAD (lab_game.py)
                self.lab.on_hello(caps, self.game)
            disc = self._hello_disc(body)
            log.info("HELLO ver %d caps %08X game %08X %r; name %r%s%s", ver, caps, self.game, self.title, name,
                     "; back from %08X" % was if was else "", disc)
            nb = name.encode("ascii")
            caps_out = CAPS if self.links else CAPS & ~(CAP_PEERS | CAP_PLAY)
            if self.launcher and self.launcher.available():
                caps_out |= CAP_LAUNCH
            if self.lobby_disc_here():
                caps_out |= CAP_LOBBY_DISC
            if self.lab:  # lab mode hook (helper/lab_mode.py)
                caps_out |= self.lab.caps()
            caps_out |= self.debug_caps
            if self.keep_line:
                caps_out |= CAP_KEEP_LINE
            body_out = bytes([VERSION]) + struct.pack(">I", caps_out) + bytes([len(nb)]) + nb + struct.pack(">I", was)
            pend = self._pending()
            if ver >= LOBBY_SATURN_VERSION and pend:
                body_out += struct.pack(">I", pend[0]) + _pack_str(pend[1], 12)
                log.info("pending start: %08X with %s", pend[0], pend[1])
            return encode(T_WELCOME, seq, body_out)
        if ftype not in self.KNOWN:
            log.debug("type %02X ignored", ftype)
            return None
        if not call["hello"]:
            return self._error(seq, E_NEED_HELLO)
        if self.links and (ftype != T_POLL or call["ver"] < LOBBY_SATURN_VERSION or (len(body) >= 2 and body[1] & 1)):
            self.links.touch()
        if ftype == T_SAVE_PUT:
            return self._save_put(call, seq, body)
        if ftype == T_SAVE_Q:
            return self._save_q(seq, body)
        if ftype == T_SET_NAME:
            raw, _ = _lenstr(body, 0, 12)
            name = _ascii(raw).strip() if raw is not None else ""
            if not NAME_RE.fullmatch(name):
                log.info("SET_NAME %r refused", raw)
                return self._error(seq, E_BAD_NAME)
            try:
                self.player.save(name)
            except OSError as e:
                log.warning("SET_NAME %r: cannot write %s (%s)", name, self.player.path, e)
                return self._error(seq, E_STORE)
            log.info("SET_NAME %r stored in %s", name, self.player.path)
            if self.links:
                self.links.set_local(name=name)
            return self._ok(seq)
        if ftype == T_MY_GAME:
            same = len(body) >= 4 and struct.unpack(">I", body[:4])[0] == self.game
            if self.links and not same:     # the switchboard repeats HELLO's game: a start agreed since then stands
                self.links.clear_ready("MY_GAME")
            if not self._set_game(body, 0):
                return self._error(seq, E_BAD_BODY)
            if self.pick == self.game:
                self._set_pick(0)
            log.info("MY_GAME %08X %r", self.game, self.title)
            if self.lab:    # lab mode hook: a game step's session file is published now (lab_game.py)
                self.lab.on_my_game(self.game)
            return self._ok(seq)
        if ftype == T_POLL:
            if self.links and self.links.returning and not call.get("returning") and \
                    not (self.load and self.load[0] == LOBBY_PICK):
                self.links.set_returning(False)
            start = self.links.start_body() if self.links else None
            ls = self.links.ls if self.links else None
            if ls and ls.pending and not ls.save_wait and ls.game == self.game:
                start = ls.pending
            if start:
                return encode(T_START, seq, start)
            load = self._load_body()
            if load:
                return encode(T_LOAD, seq, load)
            busy = F_GAMES_BUSY if self._games_busy() else 0
            if not self.links:
                return encode(T_STATE, seq, bytes([busy, 0]))
            gen = self.pick_list()[1] if call["ver"] >= LOBBY_SATURN_VERSION else 0
            return encode(T_STATE, seq, self.links.state_body(call["ver"] >= PICK_SATURN_VERSION, busy, call["ver"],
                                                              body[0] if body else 0, gen,
                                                              body[2] if len(body) >= 3 else None))
        if ftype == T_TITLE_Q:
            if len(body) < 4:
                return self._error(seq, E_BAD_BODY)
            game = struct.unpack(">I", body[:4])[0]
            title = self.links.title_for(game) if self.links else (self.title if game == self.game else "")
            return encode(T_TITLE, seq, body[:4] + _pack_str(title, TITLE_MAX))
        if ftype == T_BYE:
            log.info("BYE reason %d", body[0] if body else 0)
            if self.links:
                self.links.saturn_bye = True
            call["close"] = "BYE: the Saturn hangs up"
            call["linger"] = True
            call["keep"] = body[:1] == bytes([BYE_KEEP])
            return self._ok(seq)
        if ftype == T_GAMES_Q:
            busy = self._games_busy()
            if call["ver"] >= LOBBY_SATURN_VERSION and self.links:
                rows, gen = self.pick_list()
                return encode(T_GAMES, seq, self.shelf.page(body[0] if body else 0, rows, gen, busy))
            if self.client_games is not None:
                rows = [(gid, GAME_HERE, t) for gid, t in self.mine()[0]]
                return encode(T_GAMES, seq, self.shelf.page(body[0] if body else 0, rows, self.games_source()[0], busy))
            return encode(T_GAMES, seq, self.shelf.page(body[0] if body else 0))
        if ftype == T_PICK:
            return self._pick(seq, body)
        if ftype == T_MY_GAMES:
            return self._my_games(seq, body)
        if ftype == T_LOADING:
            return self._loading(call, seq, body)
        if ftype == T_LT_GO:
            self.lt.begin(body)
            call["lt_go"] = True
            return encode(T_GO_ACK, seq)
        if not self.links:
            return self._error(seq, E_NO_LINKS)
        if ftype in (T_ROOMS_Q, T_ROOM_Q, T_ROOM_DO):
            if not self.links.rooms_client:
                self.links.rooms_client = True      # a program that reads rooms shows them (an invite reaches it)
                self.links._info_all()
            if ftype == T_ROOMS_Q:
                return encode(T_ROOMS, seq, self.links.rooms.rooms_body(body[0] if body else 0))
            if ftype == T_ROOM_Q:
                return encode(T_ROOM, seq, self.links.rooms.room_body(body[0] if body else 0))
            last = call.get("room_do")
            if last and last[:2] == (seq, body):
                return last[2]          # a resend (our answer was lost): CREATE or INVITE must not run twice
            reply = self._room_do(seq, body)
            call["room_do"] = (seq, body, reply)
            return reply
        if ftype == T_ONLINE:
            self.links.set_online(bool(body[0]) if body else True)
            return self._ok(seq)
        if ftype in (T_ASK, T_ANSWER):
            if not body or (ftype == T_ANSWER and len(body) < 2):
                return self._error(seq, E_BAD_BODY)
            if ftype == T_ASK or body[1]:
                err = self.links.ask_peer(body[0])
            else:
                err = self.links.decline(body[0])
            return self._error(seq, err) if err else self._ok(seq)
        if ftype == T_FIND:
            return self._find(seq, body)
        if ftype == T_CANCEL_FIND:
            self.links.cancel_find()
            return self._ok(seq)
        if ftype == T_UNREADY:
            err = self.links.unready()
            return self._error(seq, err) if err else self._ok(seq)
        if ftype in (T_READY, T_GO):
            if len(body) < 5:
                return self._error(seq, E_BAD_BODY)
            idx, game = body[0], struct.unpack(">I", body[1:5])[0]
            if ftype == T_READY:
                err = self.links.ready(idx, game)
                return self._error(seq, err) if err else self._ok(seq)
            if self.links.ls and self.links.ls.pending:
                if not self.links.ls.go(game):
                    return self._error(seq, E_NO_MATCH)
                call["ls_go"] = True
                return encode(T_GO_ACK, seq)
            if not self.links.go(idx, game):
                log.info("GO %d %08X refused: no such start pending", idx, game)
                return self._error(seq, E_NO_MATCH)
            call["go"] = True
            call["relay_game"] = game
            return encode(T_GO_ACK, seq)
        if not body:
            return self._error(seq, E_BAD_BODY)
        return self._ok(seq) if self.links.drop(body[0]) else self._error(seq, E_NO_PEER)

    def _room_do(self, seq, body):
        """ROOM_DO: op u8, a u8, b u32 -> OK arg, or ERROR. a: a peer idx (0: us), a seat (FF: none) or a room."""
        if len(body) < 6:
            return self._error(seq, E_BAD_BODY)
        op, a, b = body[0], body[1], struct.unpack(">I", body[2:6])[0]
        R, L = self.links.rooms, self.links

        def hid_of(idx):
            if idx == 0:
                return L.hid
            p = L._peer_by_idx(idx)
            return p.hid if p is not None else None
        seat = None if a == SEAT_NONE else a
        if op == RO_CREATE:
            err, arg = R.create(private=bool(a))
        elif op == RO_JOIN:
            rid = R.by_handle(a)
            err, arg = R.join(rid, watch=bool(b)) if rid is not None else (E_NO_ROOM, 0)
        elif op == RO_LEAVE:
            err, arg = R.leave()
        elif op == RO_INVITE:
            h = hid_of(a)
            err, arg = R.invite(h) if h else (E_NO_PEER, 0)
        elif op == RO_ANSWER:
            rid = R.by_handle(a)
            err, arg = R.answer(rid, bool(b)) if rid is not None else (E_NO_ROOM, 0)
        elif op == RO_GAME:
            err, arg = R.set_game(b)
        elif op == RO_PRIVATE:
            err, arg = R.set_private(bool(a))
        elif op == RO_SEAT:
            h = hid_of(b & 0xFF)
            err, arg = R.seat(h, seat) if h else (E_NO_PEER, 0)
        elif op == RO_REQUEST:
            err, arg = R.request(seat)
        elif op == RO_GRANT:
            h = hid_of(a)
            err, arg = R.grant(h, bool(b)) if h else (E_NO_PEER, 0)
        elif op == RO_START:
            err, arg = R.start()
        elif op == RO_DECIDE:
            err, arg = R.decide(a)
        elif op == RO_END:
            err, arg = R.end_game()
        elif op == RO_KICK:
            h = hid_of(a)
            err, arg = R.kick(h) if h else (E_NO_PEER, 0)
        elif op == RO_SWITCH:
            err, arg = R.switch(b)
        elif op == RO_DELAY:
            err, arg = R.set_delay_mode(a)
        elif op in (RO_WAIT, RO_UNWAIT):
            err, arg = R.wait(op == RO_WAIT)
        elif op in (RO_READY, RO_UNREADY):
            err, arg = R.set_ready(op == RO_READY)
        else:
            return self._error(seq, E_BAD_BODY)
        log.info("ROOM_DO %d %d %08X -> %s", op, a, b, "error %d" % err if err else "OK %d" % arg)
        return self._error(seq, err) if err else encode(T_OK, seq, bytes([0, min(arg, 255)]))

    def _find(self, seq, body):
        if len(body) < 3 or body[2] > ROLE_DIRECT:
            return self._error(seq, E_BAD_BODY)
        room = body[:2]
        if room != b"\x00\x00" and not all(0x30 <= b <= 0x39 for b in room):
            return self._error(seq, E_BAD_BODY)
        role, addr = body[2], None
        if role == ROLE_DIRECT:
            raw, _ = _lenstr(body, 3, 32)
            addr = parse_address(_ascii(raw)) if raw is not None else None
            if addr is None:
                return self._error(seq, E_BAD_BODY)
        if not self.links.start_find(room.decode() if room != b"\x00\x00" else None, role, addr):
            return self._error(seq, E_FULL, MAX_PEERS)
        return self._ok(seq)


# -- the browser companion: a page on the home network for this helper's player (notes/design.md, "Companion") --

WEB_PORT = 7926
WEB_POLL_S = 0.5            # how often a parked long-poll is checked for a change
# the page's looks: NAME.json beside this script (--page-theme NAME)
THEMES_DIR = os.path.join(os.path.dirname(os.path.abspath(globals().get("__file__", "sbhelper.py"))), "themes")
WEB_WAIT_S = 20.0
WEB_IDLE_S = 10.0           # a connection that has not sent a whole request by then is closed
WEB_MAX_CONNS = 16
WEB_MAX_REQ = 16384
WEB_BIND_S = 30.0           # no LAN address yet (boot, Wi-Fi): look again this often
WEB_ERRORS = {E_NOT_HOST: "Only the host can do that.", E_NO_ROOM: "That room is gone.",
              E_PRIVATE: "That room is private: you need an invite.", E_PLAYING: "That room is playing a game.",
              E_NO_GAME: "Pick a game first.", E_NOBODY: "Not enough players with the game for it.",
              E_SEAT: "That seat is taken.", E_NO_PEER: "That player is not linked.", E_FULL: "That room is full.",
              E_BUSY: "You are in a game.", E_STARTING: "The game is starting: cancel the start first.",
              E_NOT_IN_GAME: "They are not in this game: they can play from the next one.",
              E_PORT_OFF: "No pad is plugged in that port this game (a COM or OFF plays it)."}
WHERE_TEXT = {W_WITH_ME: "Playing with you", W_AWAY: "Off", W_IDLE: "Idle", W_LOST: "Lost", W_GONE: "Gone",
              W_RETURNING: "Returning", W_RECONNECTING: "Reconnecting"}
MEMBER_FLAGS = ((M_HOST, "HOST"), (M_NO_GAME, "NO GAME"), (M_LOST, "LOST"), (M_OLD, "NO ROOMS ON ITS MENU"),
                (M_LOADING, "LOADING"), (M_LOADED, "READY"))
PHASE_TEXT = ("In the room", "Starting", "Starting", "Playing")


def lan_address():
    """The address this host's default route leaves by, if it is a private one; else None (no page)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("198.51.100.1", 9))      # a route lookup only: UDP connect sends nothing
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return ip if web_host_ok(ip) else None


HOME_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
                                               "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10")]


def _home(ip):
    """A home-network address (RFC 1918, loopback, link-local); not CGNAT 100.64/10, which other customers share."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    return any(a in n for n in HOME_NETS if n.version == a.version)


def web_host_ok(ip):
    """The page may only listen on a home-network IPv4 address: never 0.0.0.0, never a public one."""
    return "." in ip and _home(ip)


def web_client_ok(ip):
    return _home(ip)


def web_hostname_ok(host):
    """The Host header: an address or a home-network name. A public name is a DNS-rebinding page, refused."""
    host = host.strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else ""
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return bool(re.fullmatch(r"[a-z0-9-]+", host)) or host.endswith((".local", ".lan", ".home", ".home.arpa",
                                                                      ".internal"))


class Companion:
    """What the page shows and does: every action is this helper's player's, under the same rules as its Saturn."""

    OPS = ("create", "join", "leave", "answer", "invite", "game", "private", "seat", "request", "grant", "start",
           "decide", "end", "kick", "lt_set", "switch", "restart", "delay")
    HOST_OPS = ("game", "private", "grant", "start", "decide", "end", "kick", "switch", "restart", "delay")
    DECIDE = {"go": DEC_GO, "wait": DEC_WAIT, "cancel": DEC_CANCEL}

    def __init__(self, helper):
        self.H, self.L = helper, helper.links
        self.cost_s, self.builds = 0.0, 0

    def _title(self, game):
        return (self.L.title_for(game) or "%08X" % game) if game else ""

    def _where(self, where, game):
        t = self._title(game)
        if where == W_SWITCHBOARD:
            return "In lobby"
        if where == W_WITH_OTHER:
            return ("Playing " + t).strip()
        if where == W_SWITCHING:
            return ("Picked " + t).strip()
        if where == W_LOADING:
            return ("Loading " + t).strip()
        return WHERE_TEXT.get(where, "Joining")

    def _mine(self):
        L, H = self.L, self.H
        if L.returning:
            return "Returning to the room"
        if L.away_said():
            return "Reconnecting"
        if H.lobby_loading or (H.launch_at is not None and H.launch_lobby):
            return "Loading the lobby"
        if L.loading or H.launch_at is not None:
            return self._where(W_LOADING, L.want or H.pick)
        where = L._where_out()
        if L.lobby_state() == LB_OFFLINE and where != W_PLAYING:
            return "Offline"
        if where == W_PLAYING:
            pt = L.patch
            if not ((L.ls is not None and L.ls.active) or (pt is not None and (pt.active or pt.held_since is not None))):
                return "Game over: press Reset" if not H.lobby_disc_here() else "Game over"
            return ("Playing " + self._title(L.local["game"])).strip()
        if where == W_SWITCHBOARD and L._lflags(False) & L_IDLE:
            return "Idle"
        return self._where(where, L.local["game"])

    def _who(self, h, r=None):
        return {"id": h.hex(), "name": self.L.rooms.name_of(h, r), "me": h == self.L.hid}

    def _member(self, r, h):
        R = self.L.rooms
        fl = r.mflags.get(h, 0)
        p = self.L.peers.get(h)
        status = self._mine() if h == self.L.hid else (self._where(*self.L._row_where(p, True, True)) if p else "")
        if r.playing:
            fl &= ~M_OLD                # a game's own switchboard never shows rooms
        live = self.L.rooms._live_ports(r)
        seat = r.seat_of(h)
        if live and (seat is None or seat >= live[1] or seat in live[2]) and status.startswith("Playing"):
            status = "Watching " + r.title
        ls = self.L.ls
        c = ls.rcfg if ls is not None and ls.rcfg and ls.rcfg["sid"] == ls.sid else None
        port = ls.port_of(h) if c else None
        if port is not None and ls.seat_gone(port) and not status.startswith("Returning"):
            status = "Left - idle pad"
        if status == "In lobby":
            status = "In the room"     # on the menu, here
        out = dict(self._who(h, r), status=status, tags=[t for bit, t in MEMBER_FLAGS if fl & bit])
        if h == R.next_host(r):
            out["tags"].append("NEXT HOST")
        if h in r.requests:
            out["wants"] = r.requests[h] + 1
        out["watching"] = r.seat_of(h) is None
        return out

    def _room(self, r):
        L, R, me = self.L, self.L.rooms, self.L.hid
        host = r.host == me
        live = R._live_ports(r)
        seats = []
        for i, s in enumerate(r.seats):
            seats.append(dict(self._member(r, s[0]), seat=i + 1) if s else {"seat": i + 1})
            if live:
                seats[-1]["port"] = "now" if i < live[1] and i not in live[2] else "off" if i < live[1] else "out"
        out = {"id": "%08x" % r.rid, "host": self._who(r.host, r), "i_host": host, "game": "%08x" % r.game,
               "title": r.title, "private": r.private, "playing": r.playing, "seats": seats,
               "delay_mode": DELAY_MODES[r.dmode],
               "watching": [self._member(r, h) for h in r.members if r.seat_of(h) is None],
               "invited": [self._who(h, r) for h in r.invites],
               "requests": [dict(self._who(h, r), seat=s + 1) for h, s in r.requests.items()],
               "my_seat": None if r.seat_of(me) is None else r.seat_of(me) + 1,
               "my_request": r.requests[me] + 1 if me in r.requests else None, "games": [],
               "phase": ("idle", "loading", "waiting", "playing")[r.phase], "secs": R.countdown(),
               "used": game_seats(r.title, r.game)[0] if r.game else ROOM_SEATS_MAX,
               "not_loaded": [R.name_of(h, r) for h in (R.missing(r) if r.phase in (PH_LOADING, PH_WAITING) else [])],
               "live": bool(live and host), "in_game": sorted(h.hex() for h in live[3]) if live else [],
               "can_ask": not host and (r.phase == PH_IDLE or bool(live)),   # a guest asks for a seat mid-game too
               "switching": bool(host and R.switching and R.switching[0] == r.rid)}
        if host:
            for g, fl, t in self.H.room_rows():
                if fl & GAME_HERE:
                    out["games"].append({"id": "%08x" % g, "title": t, "all": bool(fl & GAME_PLAYABLE),
                                         "without": [R.name_of(h, r) for h in r.members if not R.has_game(h, g)]})
            out["games"].sort(key=lambda x: (x["title"].encode("ascii", "replace"), x["id"]))     # the panel's order
        return out

    def _health(self):
        L, ls = self.L, self.L.ls
        now = L.clock()
        if ls is not None and ls.sid is not None:
            ports = ls.relay.ports if ls.relay else ls.ports
            names = ["" if s is None or s >= len(ls.srcs) or not ls.srcs[s] else ls._src_name(s) for s in ports]
            names += ["P%d" % (i + 1) for i in range(len(names), ls.seats)]
            f = ls.feed
            delay = ls.health["delay"] if ls.health else ls.delay
            out = {"kind": "lockstep", "title": self._title(ls.game), "delay": delay, "seats": ls.seats,
                   "host": L.rooms.name_of(ls.host_hid), "you_host": ls.host, "started": ls.active,
                   "you": {"seat": None if ls.seat is None else ls.seat + 1, "stalls": f.aux["stalls"],
                           "drops": f.aux["drops"], "rx_bad": f.aux["rx_bad"], "runs": f.run + 1},
                   "report": None, "desyncs": ls.relay.desync if ls.relay else None, "sid": "%08x" % ls.sid,
                   "first_differed": dict((p, f) for p, (f, _) in ls.relay.part_first.items()) if ls.relay else None}
            h = ls.health
            if h:
                rows = [dict(x, seat=i + 1, name=names[i]) for i, x in enumerate(h["rows"][:len(names)])]
                live = [x for x in rows if not x["gone"] and x["held"]]
                worst = max(live, key=lambda x: x["held"]) if live else None
                out["report"] = {"frame": h["frame"], "fps": None if h["fps"] is None else round(h["fps"], 1),
                                 "rows": [dict(x, late=None if x["late"] is None else round(x["late"])) for x in rows],
                                 "waits_on": worst["name"] if worst else None, "t": round(h["t"], 1)}
            return out, (now - h["t"]) if h else None
        pt = L.patch
        if pt is not None and pt.active:
            p = L.peers.get(pt.hid)
            return ({"kind": "relay", "title": self._title(pt.game), "partner": pt.name, "sent": pt.tx_bytes,
                     "received": pt.rx_bytes, "lost": pt.lost}, (now - p.last_rx) if p else None)
        return None, None

    def state(self):
        """(state, live): live (ages, the page's own cost) changes every call and is left out of the version."""
        t0 = time.perf_counter()
        L, R, me = self.L, self.L.rooms, self.L.hid
        mine = R.room()
        can_invite = mine is None or mine.host == me

        def where(h, status):
            r = R.room_of(h)
            if r is None or status != "In lobby":
                return status
            return "In your room" if r.host == me else "In %s's room" % R.name_of(r.host, r)
        players = [dict(self._who(me), status=where(me, self._mine()), room=mine is not None, invite=False)]
        others = []
        for p in L.shown():
            if p.state == "gone":
                continue
            status = self._where(*L._row_where(p, True, True))
            others.append(dict(self._who(p.hid), status=where(p.hid, status), room=R.in_room(p.hid),
                               free=status == "In lobby" and not R.in_room(p.hid),
                               invited=bool(mine and p.hid in mine.invites),
                               invite=can_invite and p.state == "linked" and not (
                                   mine and (p.hid in mine.members or p.hid in mine.invites))))
        players += sorted(others, key=lambda x: not x.pop("free"))     # free players first
        rooms = []
        for r in R.listed():
            if r.rid == R.mine:
                continue
            rooms.append({"id": "%08x" % r.rid, "host": self._who(r.host, r), "title": r.title,
                          "private": r.private, "playing": r.playing, "seats": len(r.seats), "taken": r.taken(),
                          "members": len(r.members), "invited": R.invited(r),
                          "who": [R.name_of(h, r) for h in r.members],
                          "can_join": not r.playing and (not r.private or R.invited(r))})
        health, age = self._health()
        code, until = R.note
        if mine:
            where = ("Your room" if mine.host == me else "%s's room" % R.name_of(mine.host, mine)) + \
                " - " + (mine.title or "no game yet") + " - " + PHASE_TEXT[mine.phase]
        else:
            where = ("Not in the lobby", "Looking for players", "In the lobby", "Left the lobby (idle)", "Offline",
                     "Lobby full", "Left the lobby (Saturn off)")[L.lobby_state()]
        prompt = L.ls.title_prompt() if L.ls is not None else None
        if prompt:
            where = prompt
        st = {"me": dict(self._who(me), status=players[0]["status"]), "lobby": L.lobby_state(), "players": players,
              "prompt": prompt,
              "mister": bool(self.H.launcher and self.H.launcher.available()),
              "where": where, "news": R.news_now()[1] or None,
              "rooms": rooms, "room": self._room(mine) if mine else None, "health": health,
              "todo": self.H.manual_step(),
              "linktest": self.H.lt.view(),
              "note": WEB_ERRORS.get(code, "Refused (error %d)." % code) if code and L.clock() < until else None}
        st.update(L.notes.view())
        self.cost_s += time.perf_counter() - t0
        self.builds += 1
        return st, {"age": None if age is None else round(age, 1),
                    "cost_ms": round(self.cost_s * 1000.0 / self.builds, 2), "builds": self.builds}

    def act(self, req):
        """(HTTP status, reply) for one action from the page."""
        L, R, me = self.L, self.L.rooms, self.L.hid
        op = req.get("op") if isinstance(req, dict) else None
        if op == "note":
            return self.L.notes.from_page(req)
        if op not in self.OPS:
            return 400, {"ok": False, "error": "Unknown action."}
        if op == "lt_set":
            return self.H.lt.set_from_page(req)
        try:
            kw = {}
            if op in ("invite", "seat", "grant", "kick"):
                kw["hid"] = bytes.fromhex(req["player"])
                if len(kw["hid"]) != 8:
                    raise ValueError("player")
            if op in ("join", "answer"):
                kw["rid"] = int(req["room"], 16)
            if op in ("seat", "request"):
                s = req.get("seat")
                kw["seat"] = None if s is None else int(s) - 1
                if kw["seat"] is not None and not 0 <= kw["seat"] < ROOM_SEATS_MAX:
                    raise ValueError("seat")
            if op in ("game", "switch"):
                kw["game"] = int(req["game"], 16)
            if op in ("create", "private"):
                kw["private"] = bool(req.get("private"))
            if op == "delay":
                kw["mode"] = DELAY_MODES.index(req["mode"])
            if op in ("grant", "answer"):
                kw["yes"] = bool(req.get("yes"))
            if op == "join":
                kw["watch"] = bool(req.get("watch"))
            if op == "decide":
                kw["what"] = self.DECIDE[req["what"]]
        except (KeyError, ValueError, TypeError, AttributeError):
            return 400, {"ok": False, "error": "Bad request."}
        r = R.room()
        hosting = r is not None and r.host == me
        if not hosting and (op in self.HOST_OPS or (op == "seat" and kw["hid"] != me) or
                            (op == "invite" and r is not None)):
            log.info("companion: %s refused: not the host", op)
            return 403, {"ok": False, "error": WEB_ERRORS[E_NOT_HOST]}
        err, arg = R.do("switch" if op == "restart" else op, **kw)
        L.touch()
        log.info("companion: %s %s -> %s", op, " ".join("%s=%s" % (k, v.hex() if isinstance(v, bytes) else v)
                                                      for k, v in sorted(kw.items())), "error %d" % err if err else "OK")
        if err:
            return 403 if err == E_NOT_HOST else 409, {"ok": False, "error": WEB_ERRORS.get(err, "Error %d." % err)}
        return 200, {"ok": True, "arg": arg}


class Web:
    """The companion page and its JSON on one TCP port, in the Server's select loop. Connection: close throughout."""

    def __init__(self, companion, sel, host="auto", port=WEB_PORT, clock=time.monotonic, udp_host="0.0.0.0",
                 listen=True):
        self.C, self.sel, self.spec, self.port, self.clock = companion, sel, host, port, clock
        self.udp_host = udp_host
        self.lsock, self.addr, self.conns = None, None, {}
        self.next_bind = 0.0
        self.said = None
        self.next_check = 0.0
        self.theme = None               # --page-theme NAME; None: the theme named like our Saturn's menu, if there is one
        self.themes_dir = THEMES_DIR
        self.theme_said = set()         # the theme problems logged (once each)
        if listen:
            self.bind()
        else:
            self.next_bind = float("inf")

    def _want(self):
        if self.spec != "auto":
            return self.spec if web_host_ok(self.spec) else None
        if self.udp_host not in ("", "0.0.0.0"):
            return self.udp_host if web_host_ok(self.udp_host) else None
        return lan_address()

    def bind(self):
        now = self.clock()
        self.next_bind = now + WEB_BIND_S
        want = self._want()
        if self.lsock is not None and want == self.addr[0]:
            return
        if want is None:
            if self.said != "none":
                log.info("companion page off for now: no private address to serve it on (looking again every %.0f s)",
                         WEB_BIND_S)
                self.said = "none"
            return
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((want, self.port))
            s.listen(8)
        except OSError as e:
            s.close()
            if self.said != ("err", want, str(e)):
                log.warning("companion page: cannot listen on %s:%d: %s", want, self.port, e)
                self.said = ("err", want, str(e))
            return
        self.close_listen()
        s.setblocking(False)
        self.lsock, self.addr = s, s.getsockname()
        self.sel.register(s, selectors.EVENT_READ, ("web", None))
        self.said = None
        log.info("companion page on http://%s:%d/ (anyone on this home network can open it; it is not reachable from "
                 "the internet)", self.addr[0], self.addr[1])

    def close_listen(self):
        if self.lsock is not None:
            self.sel.unregister(self.lsock)
            self.lsock.close()
            self.lsock = None

    def close(self):
        for sock in list(self.conns):
            self._drop(sock)
        self.close_listen()

    def next_due(self):
        due = [self.next_bind] + [c["until"] for c in self.conns.values()]
        if any("parked" in c for c in self.conns.values()):
            due.append(self.next_check)
        return max(0.0, min(due) - self.clock())

    def on_event(self, key, mask):
        if key.fileobj is self.lsock:
            try:
                sock, peer = self.lsock.accept()
            except OSError:
                return
            if not web_client_ok(peer[0]) or len(self.conns) >= WEB_MAX_CONNS:
                sock.close()
                return
            sock.setblocking(False)
            self.conns[sock] = {"peer": peer, "buf": b"", "out": b"", "until": self.clock() + WEB_IDLE_S}
            self.sel.register(sock, selectors.EVENT_READ, ("web", sock))
            return
        sock = key.fileobj
        c = self.conns.get(sock)
        if c is None:
            return
        if mask & selectors.EVENT_WRITE and c["out"]:
            self._flush(sock, c)
            return
        if mask & selectors.EVENT_READ:
            try:
                data = sock.recv(4096)
            except OSError:
                data = b""
            if not data:
                self._drop(sock)
                return
            if c["out"] or "parked" in c:
                return
            c["buf"] += data
            if len(c["buf"]) > WEB_MAX_REQ:
                return self._reply(sock, 413, {"error": "too big"})
            req = self._parse(c["buf"])
            if req is not None:
                self._serve(sock, c, *req)

    @staticmethod
    def _parse(buf):
        """(method, path, query, headers, body) once a whole request is in, else None; a bad one is ("BAD", ...)."""
        end = buf.find(b"\r\n\r\n")
        if end < 0:
            return None
        try:
            lines = buf[:end].decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers = {}
            for ln in lines[1:]:
                k, _, v = ln.partition(":")
                headers[k.strip().lower()] = v.strip()
            n = int(headers.get("content-length", "0"))
        except ValueError:
            return "BAD", "", "", {}, b""
        if len(buf) < end + 4 + n:
            return None
        path, _, query = target.partition("?")
        return method, path, query, headers, buf[end + 4:end + 4 + n]

    def handle(self, method, path, query, headers, body, client):
        """(status, content type, body, park): park is the version a long-poll waits to change from, else None."""
        if not web_client_ok(client):
            return 403, "application/json", b'{"error":"not on this network"}', None
        if not web_hostname_ok(headers.get("host", "")):
            return 403, "application/json", b'{"error":"bad Host"}', None
        if method == "GET" and path in ("/", "/index.html"):
            return 200, "text/html; charset=utf-8", self.page_for(self.page_theme()), None
        if method == "GET" and path == "/api/state":
            q = dict(kv.partition("=")[::2] for kv in query.split("&") if kv)
            ver, data = self._state()
            if q.get("v") == ver:
                return 200, "application/json", None, ver
            return 200, "application/json", data, None
        if method == "POST" and path == "/api/do":
            # a custom header and a JSON type make a browser preflight any cross-site POST, which is never answered
            if headers.get("x-switchboard") != "1" or not headers.get("content-type", "").startswith(
                    "application/json"):
                return 403, "application/json", b'{"error":"missing X-Switchboard"}', None
            try:
                req = json.loads(body.decode("utf-8"))
            except ValueError:
                return 400, "application/json", b'{"error":"bad JSON"}', None
            status, reply = self.C.act(req)
            self.next_check = 0.0           # parked polls see the change at once
            return status, "application/json", json.dumps(reply).encode(), None
        if path == "/favicon.ico":
            return 204, "text/plain", b"", None
        return 404, "application/json", b'{"error":"not found"}', None

    @property
    def page(self):
        """The page in switchboard's own look."""
        return COMPANION_HTML.encode()

    def page_theme(self):
        """The theme the page is asked for: --page-theme when given, else the one named like our Saturn's menu (its HELLO
        title, e.g. AETHER: themes/aether.json), or None."""
        if self.theme:
            return self.theme
        H = self.C.H if self.C is not None else None
        return theme_name(H.menu_title) if H is not None and H.menu_title else None

    def page_for(self, name):
        """The page in that theme's look; switchboard's own when it is None, missing or bad (a given one is logged)."""
        if not name:
            return self.page
        theme, why = load_theme(name, self.themes_dir)
        if theme is None:
            if self.theme and (name, why) not in self.theme_said:
                self.theme_said.add((name, why))
                log.warning("page theme %r: %s; the page keeps switchboard's look", name, why)
            return self.page
        return companion_html(theme).encode()

    def _state(self):
        st, live = self.C.state()
        raw = json.dumps(st, sort_keys=True)
        ver = hashlib.sha1(raw.encode()).hexdigest()[:16]
        return ver, ('{"v":"%s","live":%s,"state":%s}' % (ver, json.dumps(live), raw)).encode()

    def _serve(self, sock, c, method, path, query, headers, body):
        if method == "BAD":
            return self._reply(sock, 400, {"error": "bad request"})
        status, ctype, data, park = self.handle(method, path, query, headers, body, c["peer"][0])
        if park is not None:
            now = self.clock()
            c.update(parked=park, until=now + WEB_WAIT_S)
            if self.next_check < now:
                self.next_check = now + WEB_POLL_S
            return
        self._send(sock, c, status, ctype, data)

    def _reply(self, sock, status, obj):
        self._send(sock, self.conns[sock], status, "application/json", json.dumps(obj).encode())

    def _send(self, sock, c, status, ctype, data):
        reason = {200: "OK", 204: "No Content", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
                  409: "Conflict", 413: "Payload Too Large"}.get(status, "OK")
        head = ("HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: no-store\r\n"
                "Connection: close\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\n"
                "Content-Security-Policy: default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "frame-ancestors 'none'\r\n\r\n" % (status, reason, ctype, len(data)))
        c.pop("parked", None)
        c["out"] = head.encode() + data
        c["until"] = self.clock() + WEB_IDLE_S
        self.sel.modify(sock, selectors.EVENT_READ | selectors.EVENT_WRITE, ("web", sock))
        self._flush(sock, c)

    def _flush(self, sock, c):
        try:
            n = sock.send(c["out"])
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            return self._drop(sock)
        c["out"] = c["out"][n:]
        if not c["out"]:
            self._drop(sock)

    def _drop(self, sock):
        if self.conns.pop(sock, None) is not None:
            self.sel.unregister(sock)
        sock.close()

    def tick(self):
        now = self.clock()
        if now >= self.next_bind:
            self.bind()
        parked = [(s, c) for s, c in self.conns.items() if "parked" in c]
        if parked and now >= self.next_check:
            self.next_check = now + WEB_POLL_S
            ver, data = self._state()
            for s, c in parked:
                if c["parked"] != ver or now >= c["until"]:
                    self._send(s, c, 200, "application/json", data)
        for s, c in list(self.conns.items()):
            if "parked" not in c and now >= c["until"]:
                self._drop(s)


COMPANION_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@TITLE@@</title>
<style>
:root{--bg:#10131c;--card:#1b2030;--line:#2c3348;--fg:#e8ecf5;--dim:#8b93a8;--acc:#3d7eff;--ok:#2fb36b;--warn:#e0a526;--bad:#e0524c;
--hi:var(--acc);--grad:none;--pad-top:12px;--pad-right:12px;--pad-left:12px;--h1-spacing:.04em;--h1-height:1.35}
*{box-sizing:border-box}
body{margin:0;background:var(--grad) fixed,var(--bg);color:var(--fg);font:17px/1.35 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:760px;margin:0 auto;padding:var(--pad-top) var(--pad-right) 40px var(--pad-left)}
header{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;margin:4px 0 12px}
header>div:first-child{flex:1 1 0;min-width:0}.me{flex:none;max-width:45%}
h1{font-size:22px;margin:0;letter-spacing:var(--h1-spacing);line-height:var(--h1-height)}
h1 small{display:block;font-size:12px;letter-spacing:.32em;color:var(--hi)}
h2{font-size:15px;text-transform:uppercase;letter-spacing:.08em;color:var(--dim);margin:0 0 10px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin:0 0 12px}
.me{text-align:right}.me b{font-size:19px}
.chip{display:inline-block;font-size:12px;font-weight:600;letter-spacing:.04em;padding:3px 8px;border-radius:99px;background:#2a3147;color:#c9d0e3;margin:2px 4px 2px 0;white-space:nowrap}
.chip.ok{background:#173d2a;color:#7fe0a8}.chip.warn{background:#463710;color:#f3cd6c}.chip.bad{background:#4a1d1c;color:#f39a95}.chip.acc{background:#1c3166;color:#a9c4ff}
.row{display:flex;align-items:center;gap:10px;padding:10px 0;border-top:1px solid var(--line);min-height:64px;flex-wrap:wrap}
.row:first-of-type{border-top:0}
.row .main{flex:1 1 140px;min-width:0}.row .name{font-weight:600;font-size:18px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .sub{color:var(--dim);font-size:14px}
.seat{width:46px;height:46px;flex:none;border-radius:10px;background:#252c40;display:flex;align-items:center;justify-content:center;font-weight:700}
.row.sel{background:#1c3166;border-radius:10px;margin:0 -8px;padding:10px 8px}
.row.target{cursor:pointer}.row.target .seat{background:var(--acc);color:#fff}
.btns{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end;margin-left:auto}
.chip{max-width:100%;overflow:hidden;text-overflow:ellipsis;vertical-align:middle}
.news{background:#1c3166;border:1px solid var(--acc);border-radius:12px;padding:12px 14px;margin:0 0 12px;font-weight:600}
.where{color:var(--dim);font-size:14px;margin-top:2px}
details summary{cursor:pointer;color:var(--dim);margin-top:8px;min-height:32px}
button{font:inherit;font-weight:600;min-height:48px;min-width:48px;padding:0 16px;border-radius:10px;border:1px solid #3a4360;background:#262d42;color:var(--fg);cursor:pointer;touch-action:manipulation}
button:active{transform:translateY(1px)}
button.pri{background:var(--acc);border-color:var(--acc);color:#fff}
button.go{background:var(--ok);border-color:var(--ok);color:#06210f;font-size:20px;width:100%;min-height:60px}
button.no{background:transparent}
button:disabled{opacity:.45;cursor:default}
button.go:disabled{background:#262d42;border-color:#3a4360;color:var(--dim);opacity:1}
.big{width:100%;margin-top:8px}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.bar button{flex:1}
.bar button.fit{flex:0 0 auto;white-space:nowrap}.bar .sub{flex:1 1 160px;align-self:center}
button.seat{padding:0;min-width:46px;min-height:46px;border:0;color:var(--fg)}
.prompt{background:#463710;border-color:var(--warn);color:#f3cd6c}
.hint{background:#1c3166;border-radius:10px;padding:10px 12px;margin:8px 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.hint span{flex:1;min-width:160px}
.empty{color:var(--dim);padding:6px 0}
.toast{position:sticky;top:0;z-index:5;background:var(--bad);color:#fff;border-radius:10px;padding:12px;margin-bottom:10px;font-weight:600}
.games button{display:block;width:100%;text-align:left;margin-top:8px;min-height:56px}
.games .sub{display:block;font-weight:400;font-size:13px;color:var(--dim)}
table{width:100%;border-collapse:collapse;font-size:15px}td,th{padding:8px 4px;text-align:left;border-top:1px solid var(--line)}th{color:var(--dim);font-weight:600;font-size:13px}
.meter{height:8px;background:#252c40;border-radius:4px;overflow:hidden;min-width:60px}.meter i{display:block;height:100%;background:var(--warn)}
footer{color:var(--dim);font-size:13px;margin-top:16px}
.off{opacity:.55}
#notes form{display:flex;gap:8px;margin-top:10px}#notes input{flex:1;min-width:0;font:inherit;padding:0 10px;border-radius:10px;border:1px solid #3a4360;background:#10131c;color:var(--fg)}
</style>@@THEME@@</head>
<body><main>
<header><div><h1>@@HEADER@@</h1><div class="where" id="where"></div></div><div class="me" id="me"></div></header>
<div id="toast" class="toast" hidden></div>
<div id="app"><section><div class="empty">Connecting to your helper...</div></section></div>
<section id="notes"><h2>Notes</h2><div id="notelist" class="sub"></div><form id="noteform"><input id="notetext" maxlength="80" placeholder="A note to your room, or the lobby" autocomplete="off"><button>Send</button></form></section>
<footer>This page comes from your own Saturn's helper and acts as you. Anyone on your home network can open it; it is not reachable from the internet.</footer>
</main>
<script>
"use strict";
let S = null, V = "", sel = null, picking = false, busy = false, toastT = 0, ask = null, showOpen = false;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const chip = (t, k) => `<span class="chip ${k || ""}">${esc(t)}</span>`;

function statusChip(s) {
  if (!s) return "";
  const k = /^(playing|watching)/i.test(s) ? "ok" : /^(loading|picked|returning)/i.test(s) ? "acc" : /^(idle|off|joining)/i.test(s) ? "" : /^(lost|gone)/i.test(s) ? "bad" : /^(left|game over)/i.test(s) ? "warn" : "ok";
  return chip(s, k);
}
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, 4000);
}
async function act(body) {
  if (busy) return;
  busy = true;
  try {
    const r = await fetch("/api/do", {method: "POST", headers: {"Content-Type": "application/json", "X-Switchboard": "1"}, body: JSON.stringify(body)});
    const j = await r.json();
    if (!j.ok) toast(j.error || "Refused.");
  } catch (e) { toast("Your helper did not answer."); }
  busy = false;
  sel = null; picking = false; ask = null;
  poll(true);
}
function confirmBtn(label, question, body, cls) {
  return `<button class="${cls || ""}" data-ask='${esc(JSON.stringify({q: question, yes: label, body: body}))}'>${esc(label)}</button>`;
}
function askBar() {
  if (!ask) return "";
  return `<div class="hint"><span>${esc(ask.q)}</span>` + btn(ask.yes, ask.body, "pri") + `<button data-ui="noask" class="no">Cancel</button></div>`;
}
function btn(label, body, cls) {
  return `<button class="${cls || ""}" data-act='${esc(JSON.stringify(body))}'>${esc(label)}</button>`;
}

function backHint() {
  return S.mister ? "To come back to this room: OSD > Reset on the MiSTer." : "To come back to this room: press Reset on the Saturn (on a MiSTer: OSD > Reset).";
}
function tags(x) {
  return x.tags.map((t) => chip(t, t === "HOST" || t === "READY" || t === "NEXT HOST" ? "acc" : "warn")).join("");
}
function movable(r) { return r.phase === "idle" || r.live; }
function seatRow(r, s, host) {
  const me = S.me.id, mine = s.id === me, filled = !!s.id, out = s.seat > r.used || s.port === "out";
  let cls = "row", attrs = "";
  const target = host && sel && movable(r) && s.id !== sel && s.port !== "off";
  if (target) {
    cls += " target";
    const body = {op: "seat", player: sel, seat: s.seat};
    attrs = sel === me && out ? ` data-ask='${esc(JSON.stringify({q: "P" + s.seat + " sits out of " + (r.title || "this game") + ". Move there?", yes: "Move here", body: body}))}'`
                              : ` data-act='${esc(JSON.stringify(body))}'`;
  }
  if (sel && s.id === sel) cls += " sel";
  let label = "";
  if (target) label = attrs;
  else if (movable(r) && host && filled) label = ` data-sel="${esc(s.id)}"`;
  else if (r.phase === "idle" && !host && !filled) label = ` data-ask='${esc(JSON.stringify({q: "Take P" + s.seat + (out ? " (it sits out of " + (r.title || "this game") + ")" : "") + "?", yes: "Take", body: {op: "seat", player: me, seat: s.seat}}))}'`;
  let h = `<div class="${cls}">` + (label ? `<button class="seat"${label} aria-label="P${s.seat}">P${s.seat}</button>` : `<div class="seat">P${s.seat}</div>`) + `<div class="main">`;
  if (filled) {
    const t = s.tags.includes("NO GAME") ? "" : out ? chip("SITS OUT") : s.port === "off" ? chip("NO PAD") : "";
    h += `<div class="name">${esc(s.name)}${mine ? " (you)" : ""}</div><div class="sub">${statusChip(s.status)}${tags(s)}${t}${s.wants ? chip("ASKS FOR P" + s.wants, "acc") : ""}</div>`;
  } else h += `<div class="name off">${s.port === "off" ? "No pad (COM or OFF)" : "Open"}${out ? " (sits out)" : ""}</div>`;
  h += `</div><div class="btns">`;
  if (target) h += `<button class="pri"${attrs}>Here</button>`;
  else if (r.live && host && filled && !sel) h += `<button data-sel="${esc(s.id)}">Move</button>`;
  else if (r.can_ask && r.phase !== "idle" && !mine) {
    if (r.my_request === s.seat) h += btn("Withdraw ask", {op: "request", seat: null}, "no");
    else if (s.port !== "off" && !out) h += btn("Ask for P" + s.seat, {op: "request", seat: s.seat});
  }
  else if (r.phase === "idle" && !(sel && host)) {
    if (host && filled) h += `<button data-sel="${esc(s.id)}">Move</button>`;
    else if (host) h += "";
    else if (mine) h += btn("Watch", {op: "seat", player: me, seat: null}, "no");
    else if (!filled) h += confirmBtn("Take", "Take P" + s.seat + (out ? " (it sits out of " + (r.title || "this game") + ")" : "") + "?", {op: "seat", player: me, seat: s.seat}, "pri");
    else if (r.my_request === s.seat) h += btn("Withdraw ask", {op: "request", seat: null}, "no");
    else h += btn("Ask for P" + s.seat, {op: "request", seat: s.seat});
  }
  return h + `</div></div>`;
}

function renderSwitch(r) {
  if (r.switching) return `<div class="hint"><span>Every console is leaving <b>${esc(r.title)}</b> together...</span></div>`;
  const all = r.games.filter((g) => g.all && g.id !== r.game);
  let h = `<div class="row"><div class="main"><div class="sub">Switch everyone to</div></div></div><div class="games">`;
  h += all.length ? all.map((g) => confirmBtn(g.title, "Switch everyone in the room from " + r.title + " to " + g.title + "? Every console leaves " + r.title + " now.", {op: "switch", game: g.id})).join("")
    : `<div class="empty">No other game that everyone in the room has.</div>`;
  h += `</div><div class="bar">` + confirmBtn("Restart " + r.title, "Restart " + r.title + " for everyone? Every console goes back to its start.", {op: "restart"}, "no") + `</div>`;
  return h;
}

const DELAY_NAME = {adaptive: "Adaptive", fixed: "Fixed", breaks: "Change only at breaks"};
const DELAY_HELP = {
  adaptive: "The delay goes up when the line slows down and comes back down after.",
  fixed: "Measured in the first minute of the game, then kept: on a slow line the game slows down instead.",
  breaks: "Like Adaptive, but it only changes in a pause: no pad changes for a second, or a loading wait."};

function renderRoom(r) {
  const me = S.me.id, host = r.i_host, counting = r.phase === "idle" && r.secs != null;
  let h = `<section><h2>Your room</h2>` + askBar();
  h += `<div class="row"><div class="main"><div class="name">${esc(r.host.name)}'s room</div><div class="sub">`;
  h += chip(r.private ? "PRIVATE" : "PUBLIC") + (r.phase === "playing" ? chip("PLAYING", "ok") : r.playing || counting ? chip("STARTING", "acc") : "") + (host ? chip("YOU ARE THE HOST", "acc") : "");
  h += `</div></div></div>`;
  if (counting) {
    h += `<div class="hint"><span>Starting <b>${esc(r.title)}</b> in ${r.secs} s.</span></div>`;
    if (host) h += `<div class="bar">` + btn("Cancel the start", {op: "decide", what: "cancel"}, "no") + `</div>`;
  }
  if (r.phase === "loading" || r.phase === "waiting") {
    const n = r.not_loaded.length, secs = r.secs === null ? "" : ` (${r.secs} s)`;
    h += `<div class="hint"><span>Starting <b>${esc(r.title)}</b>${n ? `: waiting for ${n} to load: ${esc(r.not_loaded.join(", "))}` : ": everyone is in"}${secs}. ${backHint()}</span></div>`;
    if (host) h += `<div class="bar">` + (r.phase === "waiting" ? btn("Start without them", {op: "decide", what: "go"}, "go") + btn("Wait", {op: "decide", what: "wait"}) : "") + btn("Cancel the start", {op: "decide", what: "cancel"}, "no") + `</div>`;
  }
  if (r.phase === "playing") {
    const away = r.seats.filter((s) => s.id && /^Playing/.test(s.status || "")).map((s) => s.name).filter((n) => n !== S.me.name);
    const meIn = /^Playing/.test(S.me.status || "");
    h += `<div class="hint"><span>Playing <b>${esc(r.title)}</b>.${!meIn && away.length ? " Waiting for " + esc(away.join(", ")) + " to come back" + (r.secs != null ? ` (${r.secs} s)` : "") + "." : " " + backHint()}${r.live ? " Move a player to change ports now." : ""}</span></div>`;
    if (host) h += `<div class="bar">` + confirmBtn("End game - back to room", "End " + (r.title || "the game") + " for everyone and go back to the room?", {op: "end"}, "go") + `</div>`;
  }
  if (host && r.title && r.phase !== "idle") h += renderSwitch(r);
  h += `<div class="row"><div class="main"><div class="sub">Game</div><div class="name">${esc(r.title || "No game picked yet")}</div></div>`;
  if (host && !r.playing) h += `<div class="btns"><button data-ui="pick">${picking ? "Close" : "Pick a game"}</button></div>`;
  h += `</div>`;
  if (host && picking) {
    h += `<div class="games">` + (r.games.length ? r.games.map((g) => `<button data-act='${esc(JSON.stringify({op: "game", game: g.id}))}' class="${g.id === r.game ? "pri" : ""}">${esc(g.title)}<span class="sub">${g.all ? "Everyone in the room has it" : "Not on: " + esc(g.without.join(", "))}</span></button>`).join("") : `<div class="empty">No online games on this console.</div>`) + `</div>`;
  }
  if (sel) {
    const who = [...r.seats, ...r.watching].find((x) => x.id === sel);
    const now = r.live ? " (it takes effect now, on every console)" : "";
    h += `<div class="hint"><span>Move <b>${esc(who ? who.name : "?")}</b>: tap a seat${r.watching.length ? " or a watcher to swap" : ""}${now}, or</span>` + btn("Watch", {op: "seat", player: sel, seat: null}) +
      (sel !== me && !r.live ? confirmBtn("Remove", "Remove " + (who ? who.name : "them") + " from the room?", {op: "kick", player: sel}, "no") : "") +
      `<button data-ui="cancel" class="no">Cancel</button></div>`;
  }
  const taken = r.seats.filter((s) => s.id).length;
  h += `<h2 style="margin-top:14px">Seats ${taken}/${r.seats.length}</h2>`;
  const expand = showOpen || (host && sel);
  let open = 0;
  for (const s of r.seats) {
    if (s.id || expand || (r.can_ask && r.phase !== "idle" && s.port === "now")) h += seatRow(r, s, host);
    else if (s.seat <= r.used) open++;
  }
  if (!expand && open) h += `<div class="bar"><button data-ui="open">+ ${open} open seat${open === 1 ? "" : "s"}</button></div>`;
  else if (showOpen) h += `<div class="bar"><button data-ui="open" class="no">Fewer rows</button></div>`;
  if (r.used < r.seats.length) h += `<div class="sub" style="margin-top:6px">P${r.used + 1}-P${r.seats.length} sit out in ${esc(r.title || "this game")}.</div>`;
  h += `<h2 style="margin-top:14px">Watching (${r.watching.length})</h2>`;
  if (!r.watching.length) h += `<div class="empty">Nobody. A player who watches sees the game but holds no seat.</div>`;
  const selSeat = sel ? r.seats.find((x) => x.id === sel) : null;
  for (const w of r.watching) {
    const mine = w.id === me;
    const swap = host && movable(r) && selSeat && (!r.live || r.in_game.includes(w.id));
    const body = swap ? {op: "seat", player: w.id, seat: selSeat.seat} : null;
    h += `<div class="row${sel === w.id ? " sel" : ""}${swap ? " target" : ""}"><div class="seat">&mdash;</div><div class="main"><div class="name">${esc(w.name)}${mine ? " (you)" : ""}</div><div class="sub">${statusChip(w.status)}${tags(w)}${w.wants ? chip("ASKS FOR P" + w.wants, "acc") : ""}</div></div><div class="btns">`;
    if (swap) h += btn("In for " + selSeat.name, body, "pri");
    else if (host && movable(r) && !sel) h += `<button data-sel="${esc(w.id)}">Move</button>`;
    h += `</div></div>`;
  }
  if (r.requests.length) {
    h += `<h2 style="margin-top:14px">Requests</h2>`;
    for (const q of r.requests) {
      h += `<div class="row"><div class="main"><div class="name">${esc(q.name)}</div><div class="sub">asks for P${q.seat}</div></div><div class="btns">`;
      if (host) h += btn("Give P" + q.seat, {op: "grant", player: q.id, yes: true}, "pri") + btn("Ignore", {op: "grant", player: q.id, yes: false}, "no");
      else if (q.me) h += btn("Withdraw", {op: "request", seat: null}, "no");
      h += `</div></div>`;
    }
  }
  if (r.invited.length) h += `<div class="sub" style="margin-top:8px">Invited: ${r.invited.map((x) => esc(x.name)).join(", ")}</div>`;
  if (r.delay_mode) {
    h += `<div class="row"><div class="main"><div class="sub">Input delay</div><div class="name">${DELAY_NAME[r.delay_mode]}</div><div class="sub">${DELAY_HELP[r.delay_mode]}</div></div></div>`;
    if (host) h += `<div class="bar">` + ["adaptive", "fixed", "breaks"].map((m) => btn(DELAY_NAME[m], {op: "delay", mode: m}, m === r.delay_mode ? "pri" : "")).join("") + `</div>`;
  }
  if (host && !r.playing) {
    h += `<div class="bar">` + btn(r.private ? "Make it public" : "Make it private", {op: "private", private: !r.private}, "fit") + `<span class="sub">${r.private ? "Private: only players you invite can join." : "Public: anyone in the lobby can join."}</span></div>`;
    if (!counting) h += `<div class="bar">` + (r.title ? btn("Start " + r.title, {op: "start"}, "go") : `<button class="go" disabled>Start</button><span class="sub">Pick a game first.</span>`) + `</div>`;
  }
  h += `<div class="bar">` + (host && r.seats.concat(r.watching).filter((x) => x.id).length > 1 ?
    confirmBtn("Leave the room", "Leave your room? The next player becomes the host.", {op: "leave"}, "no") : btn("Leave the room", {op: "leave"}, "no")) + `</div></section>`;
  return h;
}

function renderHealth(x, live) {
  if (!x) return "";
  let h = `<section><h2>Connection</h2>`;
  if (x.kind === "relay") {
    h += `<div class="sub">${esc(x.title)} with ${esc(x.partner)}, through the relay (no input delay: the game paces itself).</div>`;
    h += `<details><summary>Details</summary><table><tr><th>Sent</th><th>Received</th><th>Lost payloads</th><th>Heard</th></tr><tr><td>${x.sent} B</td><td>${x.received} B</td><td>${x.lost}</td><td>${live.age == null ? "-" : live.age + " s ago"}</td></tr></table></details>`;
    return h + `</section>`;
  }
  h += `<div class="sub">${esc(x.title)}: ${x.seats} seats, input delay ${x.delay} frames, host ${esc(x.host)}${x.you_host ? " (you)" : ""}. You: ${x.you.seat ? "P" + x.you.seat : "watching"}.</div>`;
  const rep = x.report;
  if (!rep) return h + `<div class="empty">No report from the host yet.</div></section>`;
  const tot = rep.rows.reduce((a, r) => a + (r.held || 0), 0) || 1;
  h += `<div class="sub" style="margin:6px 0">Frame ${rep.frame}, ${rep.fps == null ? "?" : rep.fps} frames/s. ${rep.waits_on ? "The host waits most on <b>" + esc(rep.waits_on) + "</b>." : ""} Report ${live.age == null ? "" : live.age + " s old"}.</div>`;
  h += `<details><summary>Details</summary><table><tr><th>Seat</th><th>Player</th><th>Waited on</th><th>Late</th></tr>`;
  for (const r of rep.rows) {
    const share = Math.round(100 * (r.held || 0) / tot);
    h += `<tr class="${r.gone ? "off" : ""}"><td>P${r.seat}</td><td>${r.name ? esc(r.name) + (r.gone ? " (gone)" : "") : "empty"}</td><td><div class="meter"><i style="width:${share}%"></i></div>${share}%</td><td>${r.late == null ? "?" : r.late + " ms"}</td></tr>`;
  }
  h += `</table><div class="sub" style="margin-top:6px">"Waited on": the share of frames the host held for that seat's pad last. "Late": how long after a frame's first pad that seat's pad came in, on the host's clock.</div></details>`;
  return h + `</section>`;
}

function ltRow(label, key, opts, cur) {
  return `<div class="bar"><span class="sub fit" style="flex:0 0 96px">${esc(label)}</span>` + opts.map((t, i) => {
    const v = Array.isArray(t) ? t[1] : i, name = Array.isArray(t) ? t[0] : t;
    return btn(name, {op: "lt_set", [key]: v}, (v === cur ? "pri " : "") + "fit");
  }).join("") + `</div>`;
}
const unk = (v, unit) => v == null ? "unknown" : (typeof v === "number" ? Math.round(v * 10) / 10 : v) + (unit || "");
function renderLinkTest(x) {
  if (!x) return "";
  const c = x.cfg, o = x.options, s = x.saturn, h = x.helper;
  let t = `<section><h2>Link test ${x.active ? "- on your Saturn now" : "- ended"}</h2>`;
  t += `<div class="sub">CONNECT <b>${esc(x.connect || "unknown")}</b> &middot; dial ${esc(x.dial || "unknown")} &middot; ${x.seconds} s &middot; ${esc(c.text)}</div>`;
  if (x.active) {
    t += `<div class="bar">` + btn(c.run ? "Stop traffic" : "Start traffic", {op: "lt_set", run: c.run ? 0 : 1}, c.run ? "no" : "pri") +
      btn("Sweep", {op: "lt_set", action: "sweep"}) + btn("Stop sweep", {op: "lt_set", action: "stop_sweep"}, "no") + `</div>`;
    t += ltRow("Size (B)", "size", o.sizes.map((v) => [String(v), v]), c.size);
    t += ltRow("Rate", "rate", o.rates, c.rate) + ltRow("Direction", "dir", o.dirs, c.dir) + ltRow("Mode", "mode", o.modes, c.mode);
    t += `<div class="bar"><span class="sub fit" style="flex:0 0 96px">Players</span>` + (x.players.length ? x.players.map((p) =>
      btn(p.name + (p.kind ? " (" + p.kind + ")" : "") + (p.linked ? "" : " lost"), {op: "lt_set", toggle: p.id}, (p.selected ? "pri " : "") + "fit")).join("") : `<span class="sub">Nobody linked.</span>`) + `</div>`;
    t += `<details><summary>Modem (applied by redialling)</summary>` + ltRow("Error corr.", "ec", o.ec, c.ec) + ltRow("Compression", "comp", o.comp, c.comp) +
      ltRow("Modulation", "mod", o.mod, c.mod) + ltRow("Report", "rep", o.rep, c.rep) + `<div class="bar">` + btn("Redial now", {op: "lt_set", action: "redial"}, "fit") +
      btn("Redial with the defaults", {op: "lt_set", action: "redial_defaults"}, "fit") + `</div></details>`;
  }
  const f = s ? s.ms_per_field : 16.7;
  const ms = (v) => v == null ? "" : " (" + Math.round(v * f) + " ms)";
  t += `<table><tr><th></th><th>Saturn</th><th>Helper</th></tr>`;
  if (s) {
    t += `<tr><td>Round trip</td><td>min ${unk(s.rtt_min)} / med ${unk(s.rtt_med)}${ms(s.rtt_med)} / p90 ${unk(s.rtt_p90)} fields, n ${s.rtt_n}</td><td>${h ? `min ${unk(h.rtt_min)} / med ${unk(h.rtt_med)} / p90 ${unk(h.rtt_p90)} ms, n ${h.rtt_n}` : "unknown"}</td></tr>`;
    t += `<tr><td>Up</td><td>${s.up_Bps} B/s, ${s.up_pps}/s</td><td>${h ? unk(h.up_Bps) + " B/s" : "unknown"}</td></tr>`;
    t += `<tr><td>Down</td><td>${s.down_Bps} B/s, ${s.down_pps}/s</td><td>${h ? unk(h.down_Bps) + " B/s" : "unknown"}</td></tr>`;
    t += `<tr><td>Loss</td><td>bad ${s.bad}, lost ${s.gaps}, resent ${s.resends}, not sent ${s.skipped}</td><td>${h ? `bad ${h.bad}, lost ${h.gaps}, resent ${h.resends}, not sent (line full) ${h.dropped}` : ""}</td></tr>`;
    t += `<tr><td>UART</td><td>overruns ${s.overruns}, framing ${s.framing}, CTS low ${unk(s.cts_low)} fields</td><td>Saturn fields/s ${unk(h && h.saturn_fps)}</td></tr>`;
    t += `<tr><td>Lockstep</td><td>${s.steps_per_s == null ? "free running" : s.steps_per_s + " steps/s, stalled " + s.stall_fields + " fields"}</td><td></td></tr>`;
    t += `<tr><td>Test's cost</td><td>UART unserviced up to ${unk(s.svc_gap_max_us, " us")}, drawing ${unk(s.draw_us_per_s, " us/s")}, control ${s.ctl_up_Bps}/${s.ctl_down_Bps} B/s</td><td>${h ? "control " + unk(h.ctl_up_Bps) + "/" + unk(h.ctl_down_Bps) + " B/s" : ""}</td></tr>`;
    t += `</table>`;
    if (s.peers.length) {
      t += `<table><tr><th>Player</th><th>Kind</th><th>Round trip</th><th>Offset (med/min)</th><th>Drift</th><th>Lost</th></tr>`;
      for (const r of s.peers) t += `<tr><td>${esc(r.name || "#" + r.idx)}</td><td>${["no packets yet", "Saturn", "helper echo"][r.kind] || "?"}</td><td>${r.rtt == null ? "unknown" : r.rtt + " fields" + ms(r.rtt)}</td><td>${unk(r.off_med)} / ${unk(r.off_min)}</td><td>${r.drift == null ? "unknown" : r.drift + " fields/min"}</td><td>${r.gaps}</td></tr>`;
      t += `</table>`;
    }
    t += `<div class="sub" style="margin-top:6px">Saturn: counted on the Saturn in video fields (${f} ms), report ${s.age} s old. Helper: its own clock; its round trip is echo sent to the Saturn's next packet, less the fields the Saturn held it. Log: ${esc(x.log || "none")}</div>`;
  } else t += `<tr><td colspan="3" class="empty">No report from the Saturn yet.</td></tr></table>`;
  if (x.sweep.length) {
    t += `<h2 style="margin-top:14px">Sweep</h2><table><tr><th>Step</th><th>Size</th><th>Players</th><th>Round trip med/p90</th><th>Up/Down B/s</th><th>Lost</th><th>Result</th></tr>`;
    for (const r of x.sweep) t += `<tr class="${r.verdict === "ok" ? "" : "off"}"><td>${esc(r.phase)}</td><td>${r.size}</td><td>${r.players}</td><td>${unk(r.rtt_med)} / ${unk(r.rtt_p90)}</td><td>${r.up_Bps}/${r.down_Bps}</td><td>${r.gaps}${r.skipped ? " +" + r.skipped + " unsent" : ""}</td><td>${esc(r.verdict)}</td></tr>`;
    t += `</table>`;
  }
  return t + `</section>`;
}

function render(live) {
  const st = S;
  renderNotes(st);
  $("me").innerHTML = `<b>${esc(st.me.name || "PLAYER")}</b><br>${statusChip(st.me.status)}`;
  $("where").textContent = st.where || "";
  let h = "";
  if (st.prompt) h += `<div class="news prompt">${esc(st.prompt)}</div>`;
  if (st.news) h += `<div class="news">${esc(st.news)}</div>`;
  if (st.todo) h += `<div class="news prompt">${esc(st.todo)}</div>`;
  if (st.note) h += `<section style="border-color:var(--warn)">${esc(st.note)}</section>`;
  const inv = st.rooms.filter((r) => r.invited);
  for (const r of inv) {
    h += `<section style="border-color:var(--acc)"><div class="name">${esc(r.host.name)} invites you${r.title ? " to " + esc(r.title) : ""}</div>${st.room ? `<div class="sub">You'll leave ${esc(st.room.host.name)}'s room.</div>` : ""}<div class="bar">${btn("Accept", {op: "answer", room: r.id, yes: true}, "pri")}${btn("Decline", {op: "answer", room: r.id, yes: false}, "no")}</div></section>`;
  }
  h += renderLinkTest(st.linktest);
  if (st.room) h += renderRoom(st.room);
  h += renderHealth(st.health, live);
  if (st.lobby === 4) {
    $("app").innerHTML = h + `<section><div class="empty">You are offline. Choose Go online on your Saturn to see the players and rooms.</div></section>`;
    return;
  }
  h += `<section><h2>Rooms (${st.rooms.length})</h2>`;
  if (!st.rooms.length) h += `<div class="empty">No other rooms.</div>`;
  for (const r of st.rooms) {
    h += `<div class="row"><div class="main"><div class="name">${esc(r.host.name)}'s room</div><div class="sub">${esc(r.title || "no game yet")} &middot; ${r.taken}/${r.seats} seats ${r.private ? chip("PRIVATE") : ""}${r.playing ? chip("PLAYING", "ok") : ""}</div><div class="sub">${esc(r.who.join(", "))}</div></div><div class="btns">`;
    if (r.can_join) h += btn("Join", {op: "join", room: r.id}, "pri") + btn("Watch", {op: "join", room: r.id, watch: true});
    h += `</div></div>`;
  }
  if (!st.room) h += `<div class="bar">${btn("Create a room", {op: "create"}, "pri fit")}${btn("Private room", {op: "create", private: true}, "fit")}</div><div class="sub" style="margin-top:6px">A private room: only players you invite can join.</div>`;
  const others = st.players.length - 1;
  h += `</section><section><h2>Players here: ${others ? "you + " + others : "just you"}</h2>`;
  for (const p of st.players) {
    h += `<div class="row"><div class="main"><div class="name">${esc(p.name)}${p.me ? " (you)" : ""}</div><div class="sub">${statusChip(p.status)}${p.invited ? chip("INVITED", "acc") : ""}</div></div><div class="btns">${p.invite ? btn("Invite", {op: "invite", player: p.id}) : ""}</div></div>`;
  }
  h += `</section>`;
  $("app").innerHTML = h;
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-act],[data-sel],[data-ui],[data-ask]");
  if (!b || (b.disabled)) return;
  if (b.dataset.ask) { ask = JSON.parse(b.dataset.ask); render(lastLive); window.scrollTo({top: 0}); return; }
  if (b.dataset.act) { act(JSON.parse(b.dataset.act)); return; }
  if (b.dataset.ui === "noask") { ask = null; render(lastLive); return; }
  if (b.dataset.ui === "open") { showOpen = !showOpen; render(lastLive); return; }
  if (b.dataset.sel) { sel = b.dataset.sel; picking = false; render(lastLive); return; }
  if (b.dataset.ui === "cancel") { sel = null; render(lastLive); }
  if (b.dataset.ui === "pick") { picking = !picking; render(lastLive); }
});

function renderNotes(st) {
  const n = st.notes || [];
  $("notelist").innerHTML = n.length ? n.slice().reverse().map((x) => `<div><b>${esc(x.me ? "You" : x.from)}</b>${x.room ? "" : " (lobby)"}: ${esc(x.text)}</div>`).join("") : `<div class="empty">No notes yet.</div>`;
}
$("noteform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const t = $("notetext"), text = t.value.trim();
  if (!text) return;
  try {
    const r = await fetch("/api/do", {method: "POST", headers: {"Content-Type": "application/json", "X-Switchboard": "1"}, body: JSON.stringify({op: "note", text: text})});
    const j = await r.json();
    if (j.ok) t.value = ""; else toast(j.error || "Refused.");
  } catch (err) { toast("Your helper did not answer."); }
  poll(true);
});

let lastLive = {}, polling = 0, ctl = null;
async function poll(now) {
  const mine = ++polling;
  if (ctl) ctl.abort();
  ctl = new AbortController();
  try {
    const r = await fetch("/api/state" + (now || !V ? "" : "?v=" + V), {cache: "no-store", signal: ctl.signal});
    if (mine !== polling) return;
    if (r.ok) {
      const j = await r.json();
      if (mine !== polling) return;
      V = j.v; S = j.state; lastLive = j.live;
      if (sel && S.room && ![...S.room.seats, ...S.room.watching].some((x) => x.id === sel)) sel = null;
      render(j.live);
    }
  } catch (e) {
    if (mine !== polling) return;
    $("app").innerHTML = `<section><div class="empty">Your helper is not answering. Trying again...</div></section>`;
    await new Promise((res) => setTimeout(res, 3000));
  }
  if (mine === polling) setTimeout(poll, 50);
}
poll(true);
</script></body></html>
"""


THEME_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
THEME_VAR_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
THEME_VALUE_RE = re.compile(r"^[^<>{};\\\"]{1,200}$")  # one CSS value: it cannot leave its declaration or the <style>
THEME_TEXT_MAX = 40


def theme_name(title):
    """The theme a program's title names: AETHER -> aether, SATIATOR MENU -> satiator-menu; None when it names none."""
    name = re.sub(r"[^a-z0-9_-]+", "-", title.strip().lower()).strip("-")
    return name if THEME_NAME_RE.match(name) else None


def load_theme(name, folder=THEMES_DIR):
    """(theme, None) from folder/NAME.json, or (None, why). A theme is only a look: {"title": the tab's title,
    "header": [the header's line, an optional small second line], "color": the browser's theme-color, "vars": {a CSS
    variable of the page, without its --: one value}}; every key is optional. Nothing in it can stop the helper."""
    if not isinstance(name, str) or not THEME_NAME_RE.match(name):
        return None, "not a theme name"
    try:
        with open(os.path.join(folder, name + ".json"), encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return None, "no %s.json in %s" % (name, folder)
    except (OSError, ValueError) as e:
        return None, "unreadable: %s" % e
    if not isinstance(raw, dict):
        return None, "not a JSON object"
    title, header, color, cvars = raw.get("title"), raw.get("header", []), raw.get("color"), raw.get("vars", {})
    if isinstance(header, str):
        header = [header]
    if not (isinstance(header, list) and len(header) <= 2 and
            all(isinstance(x, str) and 0 < len(x) <= THEME_TEXT_MAX for x in header)):
        return None, "header: one or two short lines"
    if title is not None and not (isinstance(title, str) and 0 < len(title) <= THEME_TEXT_MAX):
        return None, "title: one short line"
    if color is not None and not (isinstance(color, str) and THEME_VALUE_RE.match(color)):
        return None, "color: one CSS colour"
    if not isinstance(cvars, dict):
        return None, "vars: an object"
    for k, v in cvars.items():
        if not (THEME_VAR_RE.match(k) and isinstance(v, str) and THEME_VALUE_RE.match(v)):
            return None, "vars: %r is not a variable name with one CSS value" % (k,)
    return {"title": title, "header": header, "color": color, "vars": dict(cvars)}, None


def _html_text(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def companion_html(theme=None):
    """The page in a theme's look (load_theme), or switchboard's own (None)."""
    theme = theme or {}
    head, header = "", theme.get("header") or ["SATURN ONLINE"]
    if theme.get("color"):
        head += '\n<meta name="theme-color" content="%s">' % _html_text(theme["color"])
    if theme.get("vars"):
        head += "\n<style>:root{%s}</style>" % ";".join("--%s:%s" % kv for kv in sorted(theme["vars"].items()))
    h1 = _html_text(header[0]) + ("<small>%s</small>" % _html_text(header[1]) if len(header) > 1 else "")
    fill = {"TITLE": _html_text(theme.get("title") or "Saturn Online"), "THEME": head, "HEADER": h1}
    return re.sub(r"@@(TITLE|THEME|HEADER)@@", lambda m: fill[m.group(1)], COMPANION_PAGE)    # one pass: text stays text


COMPANION_HTML = companion_html()


LTC_PAD = 0x13              # PAD's body in the link test stream: an LT_CTRL (linktest/lt.h)
PAD_BITS = collections.OrderedDict((("B", 0x0001), ("C", 0x0002), ("A", 0x0004), ("START", 0x0008), ("UP", 0x0010),
                                    ("DOWN", 0x0020), ("LEFT", 0x0040), ("RIGHT", 0x0080), ("L", 0x0800), ("Z", 0x1000),
                                    ("Y", 0x2000), ("X", 0x4000), ("R", 0x8000)))     # smpcpad.h PAD_*: 1 = held
PAD_ABCS = 0x000F
PAD_FIELDS = 6              # a pad command's hold when it names none
PAD_COMBO_FIELDS = 20       # menu: A+B+C+Start held past the discs' PAD_COMBO_FRAMES (8)
CTL_SOCK = "sbhelper_ctl.sock"
CTL_WAIT_S = 15.0           # a pad or load not delivered by then is answered as failed
CTL_GAP_S = 0.1             # after a pad's hold (counted at 50 fields/s) before the next pad goes
CTL_DISCS = {"SBLINK": LT_MATCH}    # disc names whose title is not their name
CTL_LINE_MAX = 4096         # a ctl command line: a note's text and its UTF-8


def pad_body(seq, pad, fields):
    return struct.pack(">BHB", seq & 0xFF, pad & 0xFFFF, max(0, min(255, fields)))


def parse_pad(text):
    """'A+B+C+START' (or a number) -> the pad word; ValueError for an unknown button."""
    text = text.strip().upper()
    if re.fullmatch(r"0X[0-9A-F]{1,4}", text):
        return int(text, 16)
    pad = 0
    for name in re.split(r"[+,]", text):
        if name not in PAD_BITS:
            raise ValueError("unknown button %r (buttons: %s)" % (name, " ".join(PAD_BITS)))
        pad |= PAD_BITS[name]
    return pad


def pad_names(pad):
    return "+".join(n for n, b in PAD_BITS.items() if pad & b) or "none"


def ctl_path(state_file):
    return os.path.join(os.path.dirname(os.path.abspath(state_file)), CTL_SOCK)


class DebugRemote:
    """--debug-remote: `sbhelper.py ctl CMD` on a unix socket beside the state file (mode 0600). Pads go to a program
    whose HELLO said CAP_DEBUG: a T_PAD frame just before the reply to its next request, or an LT_CTRL in the link test
    stream; a load to a menu replaces the STATE answering its next POLL with a LOAD."""

    def __init__(self, server, path):
        self.srv, self.h, self.clock, self.path = server, server.helper, server.clock, path
        self.seq = 0
        self.jobs = collections.deque()     # {"kind": "pad"/"load", "sock", "t", ...}, oldest first
        self.ready_t = 0.0                  # the next pad goes no earlier: the last one's hold, then CTL_GAP_S
        self.hello_t, self.hello_caps = None, 0
        self.clients = {}
        self.menu_up = self.lab_loaded = False  # lab: our menu has polled since its HELLO; SBLINK was sent it
        self.lab_loops, self.lab_loop_n, self.lab_looping = 0, 0, False    # --lab-loop: sessions still to run
        self.lab_attach = None                  # lab_mode.attach, for the next session's Lab
        if os.path.exists(path):
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(path)
                raise OSError(errno.EADDRINUSE, "another helper answers on %s" % path)
            except (ConnectionRefusedError, FileNotFoundError):
                os.unlink(path)
            finally:
                probe.close()
        self.lsock = socket.socket(socket.AF_UNIX)
        self.lsock.bind(path)
        os.chmod(path, 0o600)
        self.lsock.listen(4)
        self.lsock.setblocking(False)
        server.sel.register(self.lsock, selectors.EVENT_READ, ("ctl", None))
        log.info("debug-remote: on; ctl socket %s", path)

    def close(self):
        for job in list(self.jobs):
            self._answer(job["sock"], "error: the helper is stopping")
        self.jobs.clear()
        for sock in list(self.clients):
            self._drop(sock)
        self.srv.sel.unregister(self.lsock)
        self.lsock.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def _drop(self, sock):
        self.clients.pop(sock, None)
        try:
            self.srv.sel.unregister(sock)
        except (KeyError, ValueError):
            pass
        sock.close()

    def _answer(self, sock, text):
        if sock is None:
            return
        try:
            sock.setblocking(True)
            sock.settimeout(1.0)
            sock.sendall((text.rstrip("\n") + "\n").encode())
        except OSError:
            pass
        self._drop(sock)

    def on_event(self, key):
        if key.fileobj is self.lsock:
            try:
                sock, _ = self.lsock.accept()
            except OSError:
                return
            sock.setblocking(False)
            self.clients[sock] = bytearray()
            self.srv.sel.register(sock, selectors.EVENT_READ, ("ctl", sock))
            return
        sock = key.fileobj
        buf = self.clients.get(sock)
        if buf is None:
            return
        try:
            data = sock.recv(1024)
        except OSError:
            data = b""
        if not data or len(buf) + len(data) > CTL_LINE_MAX:
            self._drop(sock)
            return
        buf += data
        if b"\n" not in buf:
            return
        line = bytes(buf).split(b"\n", 1)[0].decode("utf-8", "replace")
        self.srv.sel.unregister(sock)
        del self.clients[sock]
        words = line.split()
        if words and words[0].lower() == "note":
            out = self.note(line.split(None, 1)[1] if len(words) > 1 else "")
        else:
            out = self.command(words, sock)
        if out is not None:
            log.info("ctl %s: %s", line.strip(), out.splitlines()[0])
            self._answer(sock, out)
        else:
            log.info("ctl %s: queued", line.strip())

    # -- commands --

    def _mode(self):
        c = self.srv.conn
        return c["mode"] if c else None

    def where(self):
        c, h = self.srv.conn, self.h
        if not c:
            return "no call"
        if c["mode"] in ("relay", "lockstep"):
            return "game %08X %s (%s)" % (h.game, h.title, c["mode"])
        if not c["call"].get("hello"):
            return "call up, no HELLO yet"
        if c["mode"] == "linktest":
            return "disc %08X %s (link test stream)" % (h.game, h.title)
        if c["call"].get("loading"):
            return "loading a disc (LOADING sent)"
        return "menu %s" % h.title if not h.game else "disc %08X %s" % (h.game, h.title)

    def status(self):
        c, h, now = self.srv.conn, self.h, self.clock()
        caps = h.saturn_caps if c and c["call"].get("hello") else 0
        lines = ["ok status",
                 "call: %s" % ("none" if not c else "%d up, %s mode" % (c["n"], c["mode"])),
                 "where: %s" % self.where(),
                 "last_hello: %s" % ("never" if self.hello_t is None else "%.1f s ago, caps %08X" %
                                     (now - self.hello_t, self.hello_caps)),
                 "remote_pad: %s" % ("yes" if caps & CAP_DEBUG else "no"),
                 "loads_discs: %s" % ("menu" if caps & CAP_LOADS_DISCS else "mister" if self._mister() else "no"),
                 "queued: %d" % len(self.jobs)]
        lines += ["game: %08X %s" % g for g in self.h.mine()[0]]
        return "\n".join(lines)

    def _lockstep(self):
        return self.h.links.ls if self.h.links is not None else None

    def _mister(self):
        return bool(self.h.launcher and self.h.launcher.available() and self.h.client_games is None)

    def resolve(self, name):
        """(game id, title) for a disc named by id, title or CTL_DISCS name, among the games our Saturn can load."""
        games = self.h.mine()[0]
        key = re.sub(r"[^0-9A-Z]", "", name.upper())
        want = CTL_DISCS.get(key)
        if want is None and re.fullmatch(r"[0-9A-F]{8}", key):
            want = int(key, 16)
        for gid, title in games:
            if gid == want or (want is None and re.sub(r"[^0-9A-Z]", "", title.upper()) == key):
                return gid, title
        if want is not None:
            return want, ""
        return None, None

    def note(self, text):
        notes = self.h.agent_notes
        if notes is None:
            return "error: this helper has no links: nobody to send a note to"
        ok, what = notes.send(text)
        return ("ok %s (resent until acked)" if ok else "error: %s") % what

    def command(self, words, sock=None):
        """The answer's text, or None: queued, answered when delivered (or not within CTL_WAIT_S)."""
        if not words:
            return "error: no command (status, pad BUTTONS [FIELDS], load DISC, menu, note TEXT)"
        cmd, args, mode, h = words[0].lower(), words[1:], self._mode(), self.h
        if cmd == "status":
            return self.status()
        if cmd == "edge":
            ls = self._lockstep()
            if ls is None or ls.edge is None or ls.sid is None:
                return "error: no --sync edge game on this helper"
            return "ok edge %08X\n%s" % (ls.sid, ls.edge_text(self.clock() if hasattr(self, "clock") else
                                                                time.monotonic()).replace("; ", "\n"))
        if cmd not in ("pad", "load", "menu"):
            return "error: unknown command %r (status, pad BUTTONS [FIELDS], load DISC, menu, note TEXT)" % cmd
        if mode is None:
            return "error: no call: the Saturn is not on this helper's line"
        if mode == "relay" or mode == "lockstep" and cmd == "load":
            return "error: the Saturn is in a game (%s mode): the remote pad reaches switchboard discs only" % mode
        if mode == "lockstep":
            ls = self._lockstep()
            if ls is None:
                return "error: the Saturn is in a game (lockstep mode) with no session"
            if cmd == "menu":
                return ls.ctl_pad(PAD_ABCS, PAD_COMBO_FIELDS, "menu: A+B+C+START %d" % PAD_COMBO_FIELDS)
            if not args or len(args) > 2:
                return "error: pad BUTTONS [FIELDS], e.g. pad A, pad START 8, pad A+B+C+START 20"
            try:
                pad = parse_pad(args[0])
                fields = int(args[1]) if len(args) > 1 else PAD_FIELDS
            except ValueError as e:
                return "error: %s" % e
            if not 0 <= fields <= 255:
                return "error: fields is 0-255"
            return ls.ctl_pad(pad, fields, "pad %s %d" % (pad_names(pad), fields))
        caps = h.saturn_caps if self.srv.conn["call"].get("hello") else 0
        job = {"sock": sock, "t": self.clock()}
        if cmd == "pad":
            if not args or len(args) > 2:
                return "error: pad BUTTONS [FIELDS], e.g. pad A, pad START 8, pad A+B+C+START 20"
            try:
                pad = parse_pad(args[0])
                fields = int(args[1]) if len(args) > 1 else PAD_FIELDS
            except ValueError as e:
                return "error: %s" % e
            if not 0 <= fields <= 255:
                return "error: fields is 0-255"
            if not caps & CAP_DEBUG:
                return "error: %s does not take the remote pad (no CAP_DEBUG in its HELLO)" % self.where()
            job.update(kind="pad", pad=pad, fields=fields, what="pad %s %d" % (pad_names(pad), fields))
        elif cmd == "menu":
            if mode == "control" and not h.game and caps & CAP_LOADS_DISCS:
                return "ok already at the menu (%s)" % self.where()
            if caps & CAP_DEBUG:
                job.update(kind="pad", pad=PAD_ABCS, fields=PAD_COMBO_FIELDS, what="menu: A+B+C+START %d" %
                           PAD_COMBO_FIELDS)
            elif mode == "control" and caps & CAP_MENU_RETURN:
                job.update(kind="load", game=LOBBY_PICK, why=LOAD_RETURN, title="", what="menu: LOAD of the menu")
            else:
                return "error: %s takes neither the remote pad nor a LOAD back to its menu" % self.where()
        else:
            if len(args) != 1:
                return "error: load DISC (a title, an 8-digit match id, or SBLINK)"
            if mode != "control" or not self.srv.conn["call"].get("hello"):
                return "error: %s: load needs the menu on a control call" % self.where()
            game, title = self.resolve(args[0])
            if game is None:
                return "error: no game %r among the %d our Saturn can load" % (args[0], len(h.mine()[0]))
            if caps & CAP_LOADS_DISCS:
                job.update(kind="load", game=game, why=LOAD_OWN, title=title, what="load %08X %s" % (game, title))
            elif self._mister():
                g = h.shelf.find(game)
                if not (g and h._load_here(g, game, "ctl load")):
                    return "error: cannot load %08X here" % game
                return "ok load %08X %s: load_core in %.0f s" % (game, title, LAUNCH_DELAY_S)
            else:
                return "error: %s does not load discs: send menu first" % self.where()
        self.jobs.append(job)
        self.pump()
        return None

    # -- delivery --

    def _done(self, job, how):
        self.jobs.remove(job)
        if job["kind"] == "pad":
            self.ready_t = self.clock() + job["fields"] / 50.0 + CTL_GAP_S
        text = "ok %s%s, %s %.1f s after the command" % (job["what"], " (seq %d)" % job["seq"] if "seq" in job else "",
                                                         how, self.clock() - job["t"])
        log.info("ctl %s", text[3:])
        self._answer(job["sock"], text)

    def _next_pad(self):
        self.seq = self.seq % 255 + 1
        return self.seq

    def wrap(self, c, ftype, seq, reply):
        """Control mode: the reply to one request, with a queued pad before it or a queued LOAD instead of STATE."""
        if ftype == T_HELLO:
            self.hello_t, self.hello_caps = self.clock(), c["call"].get("caps", 0)
            self.menu_up = self.lab_loaded = False
            return reply
        if ftype == T_POLL and not self.h.game and self.h.saturn_caps & CAP_LOADS_DISCS:
            self.menu_up = True
        if not reply or not self.jobs or ftype == T_BYE:
            return reply
        job = self.jobs[0]
        if job["kind"] == "load":
            if ftype == T_POLL and Decoder().feed(reply)[0][0] == T_STATE:
                body = struct.pack(">IB", job["game"], job["why"]) + _pack_str(job["title"], TITLE_MAX) + \
                    _pack_str("", 12)
                self._done(job, "LOAD sent with the reply to POLL")
                return encode(T_LOAD, seq, body)
            return reply
        if self.h.saturn_caps & CAP_DEBUG and self.clock() >= self.ready_t:
            if "seq" not in job:
                job["seq"] = self._next_pad()
            frame = encode(T_PAD, 0, pad_body(job["seq"], job["pad"], job["fields"]))
            self._done(job, "sent before the reply to %02X" % ftype)
            return frame + reply
        return reply

    def pump(self):
        """The link test stream takes a pad at any time; jobs left too long are answered as failed."""
        now = self.clock()
        while self.jobs and now - self.jobs[0]["t"] >= CTL_WAIT_S:
            job = self.jobs.popleft()
            self._answer(job["sock"], "error: %s not delivered in %.0f s: no request from %s" %
                         (job["what"], CTL_WAIT_S, self.where()))
        if getattr(self.h, "lab", None) is not None:  # lab mode hook (helper/lab_mode.py)
            self._lab(self.h.lab)
        if not self.jobs or self._mode() != "linktest" or now < self.ready_t:
            return
        job = self.jobs[0]
        if job["kind"] == "pad" and self.h.lt.active:
            if "seq" not in job:
                job["seq"] = self._next_pad()
            if self.h.lt._ctl_out(LTC_PAD, pad_body(job["seq"], job["pad"], job["fields"])):
                self._done(job, "sent in the link test stream")
            else:
                self.ready_t = now + CTL_GAP_S      # the stream holds what it is sent (a lab window): look again

    def _lab(self, lab):
        """--lab with --debug-remote: our menu, back online with the session not over and no game step loading its
        own disc (S6/S7's FRONT and GAME), is sent SBLINK; with --lab-loop, a session's END goes back to the menu and
        the next session begins when SBLINK is back."""
        s = lab.session
        mode = self._mode()
        if self.lab_looping:
            if mode != "linktest":
                self.lab_looping = False
                self._next_lab(lab, "when SBLINK is back")
            return
        over = s is not None and (s.ended or s.stopped)
        if over and s.ended and not s.stopped and self.lab_loops and self.lab_attach and mode == "linktest" and \
                not self.jobs:
            caps = self.h.saturn_caps if self.srv.conn["call"].get("hello") else 0
            if not caps & CAP_DEBUG:
                # no remote pad, so no way back to the menu: the disc takes the next session's IDENT on this call,
                # which drops whatever of the last one's record is still in its RAM
                if hasattr(s, "sd_quiet") and not s.sd_quiet():
                    return
                new = self._next_lab(lab, "now, on this call (SBLINK has no remote pad)")
                body = getattr(lab, "ltgo_body", None)
                if new is not None and body is not None and self.h.lt.active:
                    new.on_lt_go(body)
                return
            self.lab_looping = True
            self.jobs.append(dict(kind="pad", pad=PAD_ABCS, fields=PAD_COMBO_FIELDS, sock=None, t=self.clock(),
                                  what="lab loop: SBLINK back to the menu (A+B+C+START %d)" % PAD_COMBO_FIELDS))
            return
        if over or self.jobs or not self.menu_up or self.lab_loaded or self.h.load is not None or \
                getattr(lab.games, "phase", None) in ("front", "game"):
            return
        game, title = self.resolve("SBLINK")
        self.lab_loaded = True
        self.jobs.append(dict(kind="load", game=game, why=LOAD_OWN, title=title, sock=None, t=self.clock(),
                              what="lab: load %08X %s" % (game, title)))

    def _next_lab(self, lab, when):
        """--lab-loop: the next session's Lab on this helper (None: the loop stopped, the disk is too full)."""
        low = lab.low_disk() if hasattr(lab, "low_disk") else None
        if low:
            log.warning("debug-remote lab: --lab-loop stops: %s (%d sessions not run)", low, self.lab_loops)
            self.lab_loops = 0
            return None
        self.lab_loops, self.lab_loop_n = self.lab_loops - 1, self.lab_loop_n + 1
        old = lab.sid
        lab.opts.session, lab.opts.loop = None, self.lab_loop_n
        try:
            lab.log.close()
        except (OSError, AttributeError):
            pass
        new = self.lab_attach(lab.sb, self.h, lab.opts)
        log.info("debug-remote lab: session %s over; loop %d begins %s (%d more after it)",
                 "?" if old is None else "%07X" % old, self.lab_loop_n, when, self.lab_loops)
        return new

    def next_due(self):
        if not self.jobs:
            return None
        now = self.clock()
        due = self.jobs[0]["t"] + CTL_WAIT_S
        if self._mode() == "linktest":
            due = min(due, self.ready_t)
        return max(0.0, due - now)


def ctl_request(path, words, timeout=CTL_WAIT_S + 5):
    """One ctl command to a running helper: (exit code, its answer)."""
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((" ".join(words) + "\n").encode())
        out = bytearray()
        while True:
            got = s.recv(4096)
            if not got:
                break
            out += got
    except (OSError, socket.timeout) as e:
        return 2, "error: no helper with --debug-remote answers on %s (%s)" % (path, e)
    finally:
        s.close()
    text = out.decode("utf-8", "replace").rstrip("\n")
    return (0 if text.startswith("ok") else 1), text


def ctl_main(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(prog="sbhelper.py ctl", description="drive a helper started with --debug-remote: "
                                 "status | pad BUTTONS [FIELDS] | load DISC | menu | note TEXT")
    ap.add_argument("--sock", default=os.environ.get("SBHELPER_CTL"), help="its socket (default: %s beside the state "
                    "file)" % CTL_SOCK)
    ap.add_argument("--player-file", default=os.environ.get("SBHELPER_PLAYER_FILE") or
                    os.path.join(here, "netlink_player.txt"))
    ap.add_argument("--state-file", default=os.environ.get("SBHELPER_STATE_FILE"))
    ap.add_argument("words", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    state = a.state_file or os.path.join(os.path.dirname(os.path.abspath(a.player_file)), "sbhelper_state.json")
    words = [re.sub(r"[\r\n]+", " ", w) for w in a.words]     # one command is one line
    code, text = ctl_request(a.sock or ctl_path(state), words)
    print(text)
    return code


class Server:
    """One local call at a time; a new connection is the same Saturn and replaces the old one."""

    def __init__(self, helper, host, port, clock=None, web=None):
        self.helper = helper
        self.sel = selectors.DefaultSelector()
        self.lsock = socket.socket()
        self.lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.lsock.bind((host, port))
        self.lsock.listen(4)
        self.lsock.setblocking(False)
        self.sel.register(self.lsock, selectors.EVENT_READ)
        self.links = helper.links
        if self.links is not None:
            self.links.drain_saturn = self._drain_saturn
        self.clock = clock or (self.links.clock if self.links else time.monotonic)
        if self.links:
            self.sel.register(self.links.udp, selectors.EVENT_READ)
            self.sel.register(self.links.wake_r, selectors.EVENT_READ)
            self.links.deliver = self._to_saturn
            self.links.hangup = self._hangup
            self.links.drop_line = self._drop_line
            if self.links.ls:
                self.links.ls.deliver = self._ls_to_saturn
        helper.lt.deliver = self._lt_to_saturn
        helper.lt.close_call = self._lt_close
        self.addr = self.lsock.getsockname()
        self.conn = None
        self.lingering = {}             # socket -> when it closes anyway
        self.ncall = 0
        self.status_file, self.status = None, None     # STATUS_FILE's path (main), what it says
        self._keep_line_s = 0.0         # --keep-line: after LOADING or a return keep the call this long (0: off)
        self.keep_line_bytes = False    # --debug-keep-line-bytes: log our Saturn's bytes during a keep-line wait
        self.debug = None               # --debug-remote: a DebugRemote
        self.web = None
        if web is not None and self.links:      # (host, port, udp host)
            self.web = Web(Companion(helper), self.sel, web[0], web[1], self.clock, web[2])

    @property
    def keep_line_s(self):
        return self._keep_line_s

    @keep_line_s.setter
    def keep_line_s(self, secs):
        self._keep_line_s = secs
        self.helper.keep_line = bool(secs)

    def _close(self, why, linger=False):
        """linger: the Saturn said BYE and hangs up next; its bytes are read and dropped until the far end closes."""
        c, self.conn = self.conn, None
        if c is None:
            return
        sock, dec = c["sock"], c["dec"]
        if "keep_t" in c:
            what = "the return" if c.get("keep_return") else "LOADING"
            last = c["last_rx"] - c["keep_t"]
            n = self._kb_end(c, why) if self.keep_line_bytes else None
            log.info("keep-line: %sthe call ended %.1f s after %s, before a reattach (%s; %s%s)",
                     "return: " if c.get("keep_return") else "", self.clock() - c["keep_t"], what, why,
                     "last byte from the Saturn %.1f s after %s" % (last, what) if last > 0 else
                     "no byte from the Saturn since %s" % what,
                     "" if n is None else "; %d bytes during the wait" % n)
        self.sel.unregister(sock)
        if linger:
            self.sel.register(sock, selectors.EVENT_READ, ("linger",))
            self.lingering[sock] = self.clock() + BYE_LINGER_S
        else:
            sock.close()
        self.helper.call_ended(c["call"])
        if self.helper.lab and not linger:  # lab mode hook (helper/lab_mode.py): the line is down now (L8)
            self.helper.lab.line_down()
        log.info("call %d closed (%s): %s", c["n"], why,
                 " ".join("%s %d" % kv for kv in sorted(dec.stats.items())))

    def _accept(self):
        sock, peer = self.lsock.accept()
        if self.conn:
            self._close("replaced by a new call")
        sock.setblocking(True)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.ncall += 1
        call, mode, now = self.helper.new_call(), "control", self.clock()
        if self.links and self.links.patch and self.links.patch.active:
            call.update(resumed=True, relay_game=self.links.resume_patch())
            mode = "relay"              # a game's redial; a switchboard's HELLO still re-attaches (held bytes)
        self.conn = {"sock": sock, "dec": Decoder(), "call": call, "n": self.ncall, "mode": mode,
                     "last_rx": now - REATTACH_QUIET_S if mode == "relay" else now, "hold": None,
                     "go": (None, None), "go_until": 0.0, "last_frame": now}
        self.sel.register(sock, selectors.EVENT_READ)
        log.info("call %d open from %s:%d%s", self.ncall, peer[0], peer[1], "; relay mode" if mode == "relay" else "")
        if self.helper.lab:  # lab mode hook (helper/lab_mode.py)
            self.helper.lab.call_accepted()

    def _hangup(self):
        if self.conn and self.conn["mode"] == "relay":
            self._close("hung up: the game's partner is gone")

    def _keep_line_frame(self, c, ftype):
        now = self.clock()
        if ftype == T_HELLO and "keep_t" in c:
            if self.keep_line_bytes:
                self._kb_end(c, "reattached")
            log.info("keep-line: %sreattached after %.1f s (HELLO)", "return: " if c.get("keep_return") else "",
                     now - c.pop("keep_t"))
            c["call"]["loading"] = False
            for k in ("keep_wait", "keep_rx", "keep_return"):
                c.pop(k, None)
        elif c["call"].get("loading") and "keep_t" not in c:
            c["keep_t"] = now
            log.info("keep-line: LOADING; the call is kept up to %.0f s for the disc to reattach", self.keep_line_s)

    def _keep_line(self, c):
        """--keep-line: a quiet LOADING call stays up until the disc's HELLO, or keep_line_s after LOADING."""
        now = self.clock()
        t = c.setdefault("keep_t", now)
        if not c.get("keep_wait") and now - c["last_rx"] >= LOADING_DROP_S:
            c["keep_wait"] = True
            log.info("keep-line: waiting for reattach (LOADING %.1f s ago; last byte from the Saturn %.1f s after it)",
                     now - t, c["last_rx"] - t)
        if now - t >= self.keep_line_s:
            log.info("keep-line: no reattach after %.1f s: hanging up (last byte from the Saturn %.1f s after LOADING)",
                     now - t, c["last_rx"] - t)
            if self.keep_line_bytes:
                self._kb_end(c, "no reattach")
            del c["keep_t"]
            self._close("keep-line: no reattach")

    def _keep_return(self, c, why):
        """--keep-line: our Saturn goes back to its menu (BYE_KEEP, or a reset): its call ends for the helper as on a
        hang-up, but the line stays up keep_line_s for the menu's HELLO on it."""
        log.info("keep-line: return (%s); the call is kept up to %.0f s for the menu to reattach", why, self.keep_line_s)
        if self.keep_line_bytes and "keep_t" in c:
            self._kb_end(c, "another return")
        self.helper.call_ended(c["call"])
        now = self.clock()
        c.update(call=self.helper.new_call(), mode="control", dec=Decoder(), hold=None, last_rx=now, keep_t=now,
                 keep_return=True)

    def _keep_return_check(self, c):
        now = self.clock()
        if now - c["keep_t"] >= self.keep_line_s:
            log.info("keep-line: return: no reattach after %.1f s: hanging up (last byte from the Saturn %.1f s after "
                     "the return)", now - c["keep_t"], c["last_rx"] - c["keep_t"])
            if self.keep_line_bytes:
                self._kb_end(c, "no reattach")
            del c["keep_t"]
            self._close("keep-line: no reattach after the return")

    def _kb_in(self, c, data, now):
        """--debug-keep-line-bytes: our Saturn's bytes during a keep-line wait; a line per KEEP_BYTES_WIN_S."""
        kb = c.get("kb")
        if kb is None:
            kb = c["kb"] = dict(t0=c["keep_t"], pre="return: " if c.get("keep_return") else "", n=0, first=now,
                                last=now, tail=b"", a5=False, shown=0, line=None)
        kb["n"] += len(data)
        kb["last"] = now
        if not kb["a5"]:
            kb["a5"] = b"\xA5\xA5" in kb["tail"] + data
            kb["tail"] = data[-1:]
        if kb["line"] and now - kb["line"][0] >= KEEP_BYTES_WIN_S:
            self._kb_flush(kb)
        if kb["line"] is None:
            kb["line"] = [now, 0, bytearray()]
        line = kb["line"]
        line[1] += len(data)
        take = data[:max(0, min(KEEP_BYTES_LINE - len(line[2]), KEEP_BYTES_MAX - kb["shown"]))]
        line[2] += take
        kb["shown"] += len(take)

    @staticmethod
    def _kb_flush(kb):
        line, kb["line"] = kb["line"], None
        if line and line[2]:
            more = line[1] - len(line[2])
            log.info("keep-line bytes: %s+%.2f s: %d bytes: %s%s", kb["pre"], line[0] - kb["t0"], line[1],
                     " ".join("%02X" % b for b in line[2]), " ... (+%d)" % more if more else "")
            if kb["shown"] >= KEEP_BYTES_MAX:
                log.info("keep-line bytes: %s%d bytes shown: the rest of this wait is counted, not shown", kb["pre"],
                         kb["shown"])

    def _kb_end(self, c, how):
        """The keep-line wait is over: its summary. Returns the bytes counted."""
        kb = c.pop("kb", None)
        if kb is None:
            log.info("keep-line bytes: %swait over (%s): no bytes from the Saturn",
                     "return: " if c.get("keep_return") else "", how)
            return 0
        self._kb_flush(kb)
        log.info("keep-line bytes: %swait over (%s): %d bytes, first +%.2f s, last +%.2f s, %s%s", kb["pre"], how,
                 kb["n"], kb["first"] - kb["t0"], kb["last"] - kb["t0"],
                 "an A5 A5 run seen" if kb["a5"] else "no A5 A5 run",
                 "; ... %d more bytes not shown" % (kb["n"] - kb["shown"]) if kb["n"] > kb["shown"] else "")
        return kb["n"]

    def _keep_line_due(self, c):
        now, t = self.clock(), c.get("keep_t", self.clock())
        due = t + self.keep_line_s
        if not c.get("keep_wait"):
            due = min(due, c["last_rx"] + LOADING_DROP_S)
        return max(0.0, due - now)

    def _after_game(self, c):
        """A lockstep call whose session is over, on a line a reset drops: the game waits on, alive, until reset."""
        launcher = self.helper.launcher
        return bool(c and c["mode"] == "lockstep" and not (self.links and self.links.ls and self.links.ls.active) and
                    not (launcher and launcher.available()))

    def _drop_line(self, why):
        """Our Saturn was reset: a modem line (a DreamPi's) is gone with it, so end ours now and the line is free
        for its redial. A MiSTer's daemon keeps the call across a reset (the launcher marks one). A RESET we just
        sent holds it until drop_due: step() drops it then (the session is over)."""
        launcher, c = self.helper.launcher, self.conn
        if not c or (launcher and launcher.available()):
            return
        if not self.drop_due(c, self.clock()):
            log.info("call %d: the line is dropped once the RESET we sent has had %.1f s", c["n"], LS_QUIET_S)
            return
        if getattr(self, "keep_line_s", 0):
            self._keep_return(c, why)
            return
        self._close(why)

    def _send(self, c, data):
        try:
            c["sock"].sendall(data)
            return True
        except OSError as e:
            self._close(str(e))
            return False

    def _to_saturn(self, data):
        c = self.conn
        if not (c and c["mode"] == "relay"):
            return False
        c.setdefault("rq", bytearray()).extend(data)
        return self._relay_flush(c)

    def _relay_flush(self, c):
        """The relay into our Saturn under the lockstep hooks' FIFO rule (LS_FIFO bytes in any LS_FIFO_WIN_S)."""
        q, win, now = c.get("rq"), c.setdefault("rwin", collections.deque()), self.clock()
        while win and win[0][0] <= now - LS_FIFO_WIN_S:
            win.popleft()
        room = LS_FIFO - sum(n for _, n in win)
        if not q or room <= 0:
            return True
        out = bytes(q[:room])
        del q[:room]
        win.append((now, len(out)))
        return self._send(c, out)

    def _relay_due(self, c):
        if not (c and c["mode"] == "relay" and c.get("rq")):
            return None
        win = c.get("rwin")
        return max(0.001, win[0][0] + LS_FIFO_WIN_S - self.clock()) if win else 0.0

    @staticmethod
    def quiet_from(c):
        """When our Saturn's silence counts from: its last byte, or a RESET we sent it after that."""
        return max(c["last_rx"], c.get("reset_t", float("-inf")))

    @staticmethod
    def drop_due(c, now):
        """Our Saturn silent LS_QUIET_S, and no RESET sent it within LS_QUIET_S: the DreamPi passes those bytes on
        before it hangs up."""
        return now - Server.quiet_from(c) >= LS_QUIET_S

    def _ls_to_saturn(self, data):
        c = self.conn
        if c and c["mode"] == "lockstep" and data == ls_reset():
            c["reset_t"] = self.clock()
        return bool(c and c["mode"] == "lockstep" and self._send(c, data))

    def _lt_to_saturn(self, data):
        c = self.conn
        return bool(c and c["mode"] == "linktest" and self._send(c, data))

    def _lt_close(self, why, linger=True):
        if self.conn and self.conn["mode"] == "linktest":
            self._close(why, linger=linger)

    def _linger_end(self, sock):
        if self.helper.lab:  # lab mode hook (helper/lab_mode.py): after a BYE, the line is down when the far end closes (L8)
            self.helper.lab.line_down()
        self.lingering.pop(sock, None)
        self.sel.unregister(sock)
        sock.close()

    def _linger_read(self, sock):
        try:
            data = sock.recv(4096)
        except OSError:
            data = b""
        if not data:
            self._linger_end(sock)

    def _read(self):
        c = self.conn
        try:
            data = c["sock"].recv(4096)
        except OSError as e:
            self._close(str(e))
            return
        if not data:
            self._close("hung up")
            return
        for line in c.setdefault("igr", IgrDiag()).feed(data):
            log.info("call %d: %s", c["n"], line)
        if c["mode"] == "relay":
            self._relay_in(c, data)
        elif c["mode"] == "lockstep":
            self._lockstep_in(c, data)
        elif c["mode"] == "linktest":
            self._linktest_in(c, data)
        else:
            now = self.clock()
            if self.keep_line_bytes and "keep_t" in c:
                self._kb_in(c, data, now)
            if c.get("keep_wait") and not c.get("keep_rx"):
                c["keep_rx"] = True
                log.info("keep-line: bytes from the Saturn again, %.1f s after LOADING (silent %.1f s)",
                         now - c["keep_t"], now - c["last_rx"])
            c["last_rx"] = now
            self._control_in(c, data)

    def _control_in(self, c, data):
        for i in range(len(data)):
            for ftype, seq, body in c["dec"].feed(data[i:i + 1]):
                c["last_frame"] = self.clock()
                reply = self.helper.handle(c["call"], ftype, seq, body)
                if self.debug:
                    reply = self.debug.wrap(c, ftype, seq, reply)
                if self.keep_line_s:
                    self._keep_line_frame(c, ftype)
                if reply and not self._send(c, reply):
                    return
                why = c["call"].pop("close", None)
                if why and c["call"].pop("keep", False) and self.keep_line_s:
                    self._keep_return(c, why)
                    continue
                if why:
                    self._close(why, linger=c["call"].pop("linger", False))
                    return
                if c["call"].pop("go", False):
                    c.update(mode="relay", go=(seq, reply), go_until=self.clock() + GO_RETRY_S, rq=bytearray())
                    log.info("call %d: relay mode", c["n"])
                    self.links.flush_early()
                    if self.conn is c and i + 1 < len(data):
                        self._relay_in(c, data[i + 1:])
                    return
                if c["call"].pop("lt_go", False):
                    c.update(mode="linktest", go=(seq, reply), go_until=self.clock() + GO_RETRY_S, lt_dec=Decoder())
                    log.info("call %d: link test mode", c["n"])
                    if self.conn is c and i + 1 < len(data):
                        self._linktest_in(c, data[i + 1:])
                    return
                if c["call"].pop("ls_go", False):
                    c.update(mode="lockstep", go=(seq, reply), go_until=self.clock() + GO_RETRY_S, ls_dec=Decoder())
                    log.info("call %d: lockstep mode", c["n"])
                    if self.conn is c and i + 1 < len(data):
                        self._lockstep_in(c, data[i + 1:])
                    return

    def _relay_in(self, c, data):
        now = self.clock()
        if now < c["go_until"] and any(t == T_GO and q == c["go"][0] for t, q, _ in Decoder().feed(data)):
            self._send(c, c["go"][1])                   # our GO_ACK was lost; this is not game data
            return
        if c["hold"] is None and now - c["last_rx"] >= REATTACH_QUIET_S:
            c.update(hold=bytearray(), hold_until=now + HOLD_S, hold_dec=Decoder(), quiet=now - c["last_rx"])
        c["last_rx"] = now
        if c["hold"] is None:
            self.links.relay_out(data)
            return
        c["hold"] += data
        if any(t == T_HELLO for t, _, _ in c["hold_dec"].feed(data)):
            held, c["hold"] = bytes(c["hold"]), None
            log.info("call %d: re-attach (HELLO after %.1fs of silence); control mode", c["n"], c["quiet"])
            c.update(mode="control", dec=Decoder())
            self._control_in(c, held)
        elif len(c["hold"]) > HOLD_MAX:
            self._release(c)

    def _drain_saturn(self):
        """Read what our Saturn sent that this process has not read yet (it was held up), before calling it quiet."""
        for _ in range(16):
            c = self.conn
            if not c or c["mode"] != "lockstep":
                return
            try:
                ready = select.select([c["sock"]], [], [], 0)[0]
            except (OSError, ValueError):
                return
            if not ready:
                return
            self._read()

    def _lockstep_in(self, c, data):
        """Game frames for the session; a switchboard's HELLO (reset, disc swap) re-attaches."""
        now = self.clock()
        frames = c["ls_dec"].feed(data)
        if now < c["go_until"] and any(t == T_GO and q == c["go"][0] for t, q, _ in frames):
            self._send(c, c["go"][1])
            return
        c["last_rx"] = now
        if any(t == T_HELLO for t, _, _ in frames):
            log.info("call %d: re-attach (HELLO in the lockstep stream); control mode", c["n"])
            c.update(mode="control", dec=Decoder())
            self._control_in(c, data)
            return
        self.links.ls.from_saturn(data)

    def _linktest_in(self, c, data):
        """The link test disc's packets; its LT_GO again (our GO_ACK was lost) or a switchboard's HELLO."""
        now = self.clock()
        frames = c["lt_dec"].feed(data)
        if now < c["go_until"] and any(t == T_LT_GO and q == c["go"][0] for t, q, _ in frames):
            self._send(c, c["go"][1])
            return
        c["last_rx"] = now
        if any(t == T_HELLO for t, _, _ in frames):
            log.info("call %d: re-attach (HELLO in the link test stream); control mode", c["n"])
            self.helper.lt.end("our Saturn re-attached")
            c.update(mode="control", dec=Decoder())
            self._control_in(c, data)
            return
        self.helper.lt.from_saturn(data)

    def _release(self, c):
        held, c["hold"] = bytes(c["hold"]), None
        self.links.relay_out(held)

    def step(self, timeout=None):
        self._write_status(self.conn)       # before a select that may wait long: the first step says idle
        for due in (self.links.next_due() if self.links else None, self.helper.next_due(),
                    self.web.next_due() if self.web else None):
            if due is not None and (timeout is None or due < timeout):
                timeout = due
        c = self.conn
        if c and c["hold"] is not None:
            due = max(0.0, c["hold_until"] - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        if c and c["mode"] == "control" and c["call"].get("loading"):
            due = self._keep_line_due(c) if self.keep_line_s else max(0.0, c["last_rx"] + LOADING_DROP_S - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        if c and c.get("keep_return") and "keep_t" in c:
            due = max(0.0, c["keep_t"] + self.keep_line_s - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        if self._after_game(c):
            due = max(0.0, self.quiet_from(c) + LS_QUIET_S - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        if self.lingering:
            due = max(0.0, min(self.lingering.values()) - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        due = self._relay_due(c)
        if due is not None:
            timeout = due if timeout is None else min(timeout, due)
        due = self.debug.next_due() if self.debug else None
        if due is not None:
            timeout = due if timeout is None else min(timeout, due)
        if self.keep_line_bytes and c and c.get("kb") and c["kb"]["line"]:
            due = max(0.0, c["kb"]["line"][0] + KEEP_BYTES_WIN_S - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        for key, mask in self.sel.select(timeout):
            if key.data and key.data[0] == "linger":
                self._linger_read(key.fileobj)
            elif key.data and key.data[0] == "web":
                self.web.on_event(key, mask)
            elif key.data and key.data[0] == "ctl":
                self.debug.on_event(key)

            elif key.fileobj is self.lsock:
                self._accept()
            elif self.conn and key.fileobj is self.conn["sock"]:
                self._read()
            elif self.links and key.fileobj in (self.links.udp, self.links.wake_r):
                self.links.on_readable(key.fileobj)
        for sock in [k for k, t in self.lingering.items() if self.clock() >= t]:
            self._linger_end(sock)
        c = self.conn
        if self._relay_due(c) is not None:
            self._relay_flush(c)
        c = self.conn
        if c and c["hold"] is not None and self.clock() >= c["hold_until"]:
            self._release(c)
        c = self.conn
        if self.keep_line_bytes and c and c.get("kb") and c["kb"]["line"] and \
                self.clock() - c["kb"]["line"][0] >= KEEP_BYTES_WIN_S:
            self._kb_flush(c["kb"])
        c = self.conn
        if c and c.get("keep_return") and "keep_t" in c:
            self._keep_return_check(c)
        c = self.conn
        if c and c["mode"] == "control" and c["call"].get("loading") and self.keep_line_s:
            self._keep_line(c)
        elif c and c["mode"] == "control" and c["call"].get("loading") and self.clock() - c["last_rx"] >= LOADING_DROP_S:
            self._close("our Saturn is booting the disc: its line is free for the disc's call")
        c = self.conn
        if self._after_game(c) and self.drop_due(c, self.clock()):
            self._drop_line("our Saturn, still in a game that ended, was reset: its line is free for its next call")
        c = self.conn
        self.helper.set_presence(bool(c and c["call"].get("hello") and
                                      (c["mode"] in ("relay", "lockstep", "linktest") or
                                       self.clock() - c["last_frame"] < PRESENT_S)))
        self._write_status(c)
        if self.links:
            self.links.tick()
        self.helper.tick()
        if self.web:
            self.web.tick()
        if self.debug:
            self.debug.pump()

    def _write_status(self, c):
        """STATUS_FILE says idle, in call or in game when that changes: a service that updates the helper restarts it
        only while it says idle."""
        L = self.links
        if (L and ((L.ls and L.ls.sid is not None) or L.patch is not None)) or (
                c and c["mode"] in ("relay", "lockstep")):
            s = "in game"
        else:
            s = "in call" if c or self.lingering else "idle"
        if not self.status_file or s == self.status:
            return
        tmp = self.status_file + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump({"state": s, "version": VERSION, "pid": os.getpid(), "t": time.time()}, f)
            os.replace(tmp, self.status_file)
            self.status = s
        except OSError as e:
            log.warning("status file %s: %s", self.status_file, e)

    def serve_forever(self):
        while True:
            self.step()

    def close(self):
        self._close("helper stopping")
        if self.debug:
            self.debug.close()
        for sock in list(self.lingering):
            self._linger_end(sock)
        if self.web:
            self.web.close()
        self.sel.unregister(self.lsock)
        self.lsock.close()
        if self.links:
            self.links.shutdown()
            self.links.close()


def build_parser():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="switchboard helper")
    ap.add_argument("--host", default=os.environ.get("SBHELPER_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("SBHELPER_PORT", "20011")))
    ap.add_argument("--player-file", default=os.environ.get("SBHELPER_PLAYER_FILE") or
                    os.path.join(here, "netlink_player.txt"))
    ap.add_argument("--state-file", default=os.environ.get("SBHELPER_STATE_FILE"),
                    help="identity and recent peers (default: sbhelper_state.json beside the player file)")
    ap.add_argument("--udp-port", type=int, default=int(os.environ.get("SBHELPER_UDP_PORT", DEFAULT_UDP_PORT)),
                    help="peer link port (0 = any)")
    ap.add_argument("--udp-host", default=os.environ.get("SBHELPER_UDP_HOST", "0.0.0.0"), help="peer link address")
    ap.add_argument("--lan-ports", default=os.environ.get("SBHELPER_LAN_PORTS", "%d-%d" % (LAN_PORTS[0], LAN_PORTS[-1])),
                    help="UDP ports a lobby announce is broadcast to on the LAN (A-B or a,b,c)")
    ap.add_argument("--lan-addr", default=os.environ.get("SBHELPER_LAN_ADDR", "255.255.255.255"),
                    help="where LAN announces are sent (127.0.0.1: helpers on this host only)")
    ap.add_argument("--lobby", choices=("on", "off"), default=os.environ.get("SBHELPER_LOBBY", "on"),
                    help="on: join the lobby while the Saturn is online; off: only FIND makes links")
    ap.add_argument("--room", default=DEFAULT_ROOM, help="matchmaker room: -1, or two digits (rooms games use)")
    ap.add_argument("--matchmaker", help="match_service.php URL (default: the installed netlink.py's, else %s)" % MATCH_URL)
    ap.add_argument("--stun", default="%s:%d" % DEFAULT_STUN, help="STUN server host:port")
    ap.add_argument("--games", action="append", default=None,
                    help="folder holding switchboard discs (repeatable; default: the Saturn games folders found)")
    ap.add_argument("--mister-cmd", default=MISTER_CMD, help="MiSTer command FIFO; picking a disc loads it if present")
    ap.add_argument("--mgl-dir", default=MGL_DIR, help="where the MGL for a picked disc is written (as %s)" % MGL_NAME)
    ap.add_argument("--rbf", default=MISTER_RBF, help="core the MGL names")
    ap.add_argument("--sync", choices=("host", "edge"), default=os.environ.get("SBHELPER_SYNC", "host"),
                    help="lockstep: host (the lockstep host bundles every frame) or edge (#20: each helper decides "
                         "its own seat's pads; only when every helper in the session takes it)")
    ap.add_argument("--session", default=os.environ.get("SBHELPER_SESSION"),
                    help="lockstep test session (JSON: game, seats, delay, pin: never move it; default %s beside the "
                         "state file, read when present)" % LS_SESSION_FILE)
    ap.add_argument("--lobby-return", choices=("on", "off"), default=os.environ.get("SBHELPER_LOBBY_RETURN", "on"),
                    help="after a game (MiSTer), load the lobby disc from the online folders")
    ap.add_argument("--web-port", type=int, default=int(os.environ.get("SBHELPER_WEB_PORT", WEB_PORT)),
                    help="the browser companion page's TCP port (0: no page)")
    ap.add_argument("--web-host", default=os.environ.get("SBHELPER_WEB_HOST", "auto"),
                    help="its address: auto (--udp-host if one is set, else this host's private LAN address), or a "
                         "private address; never 0.0.0.0 or a public address")
    ap.add_argument("--page-theme", metavar="NAME", default=os.environ.get("SBHELPER_PAGE_THEME") or None,
                    help="the companion page's look: themes/NAME.json beside this script (default: the theme named "
                         "like this Saturn's menu, e.g. AETHER: aether.json, when there is one; else switchboard's)")
    ap.add_argument("--keep-line", type=float, metavar="SECS", default=float(os.environ.get("SBHELPER_KEEP_LINE", "0")),
                    help="hardware probe: after LOADING keep the call up to SECS for the booted disc to reattach, "
                         "instead of hanging up after %.0f s of silence; likewise for the menu after a disc's return "
                         "or a game's reset (default 0: off)" % LOADING_DROP_S)
    ap.add_argument("--debug-keep-line-bytes", action="store_true",
                    default=os.environ.get("SBHELPER_DEBUG_KEEP_LINE_BYTES") == "1",
                    help="debug, with --keep-line: during a keep-line wait (after LOADING or a return) log every byte "
                         "from our Saturn in hex, a line per %.0f ms (%d bytes shown per line, %d per wait), and a "
                         "summary when the wait ends" % (KEEP_BYTES_WIN_S * 1000, KEEP_BYTES_LINE, KEEP_BYTES_MAX))
    ap.add_argument("--debug-remote", action="store_true", default=os.environ.get("SBHELPER_DEBUG_REMOTE") == "1",
                    help="unattended testing: `sbhelper.py ctl status|pad|load|menu` on %s beside the state file "
                         "drives the Saturn (pads to switchboard discs, loads to its menu)" % CTL_SOCK)
    ap.add_argument("--lag-probe", metavar="GAME[,KEY=VALUE...]", default=os.environ.get("SBHELPER_LAG_PROBE"),
                    help="lag benchmark (a PROBE=1 hook build; every helper in the session gives the same): presses "
                         "at set runs in our seat's pad, our console's reaction run per press, R-F and pauses/min "
                         "logged; GAME: %s" % ", ".join(sorted(LP_PRESETS)))
    ap.add_argument("--log-level", default="info")
    # lab mode hook (helper/lab_mode.py): the #20 measurement session; off unless --lab or SBHELPER_LAB=1
    ap.add_argument("--lab", action="store_true", default=os.environ.get("SBHELPER_LAB") == "1",
                    help="lab mode: run the #20 measurement session with a lab linktest disc (off by default)")
    ap.add_argument("--lab-role", choices=("A", "B"), default=os.environ.get("SBHELPER_LAB_ROLE", "A"),
                    help="console A leads (picks the session), B follows")
    ap.add_argument("--lab-dir", default=os.environ.get("SBHELPER_LAB_DIR"),
                    help="where the session's logs are written as it runs (default: sbhelper-lab in the system's "
                         "temp folder, /tmp: tmpfs on a MiSTer, whose SD is mounted sync); END copies them to "
                         "--lab-keep")
    ap.add_argument("--lab-keep", default=os.environ.get("SBHELPER_LAB_KEEP"),
                    help="where END copies the session's logs, and where recordings/ is (default: lab/ beside the "
                         "state file)")
    ap.add_argument("--lab-plan", default=os.environ.get("SBHELPER_LAB_PLAN", "full"),
                    help="full, short, modem (the 14400 question: the NetLink's own answers, then dials), or a JSON "
                         "list of step names to keep")
    ap.add_argument("--lab-games-json", default=os.environ.get("SBHELPER_LAB_GAMES_JSON"),
                    help="the pinned games.json the S0 gate checks against (default: games.json beside this script, "
                         "else the checkout's at the repo root)")
    ap.add_argument("--lab-commit", default=os.environ.get("SBHELPER_LAB_COMMIT"),
                    help="the switchboard commit this helper is pinned to (default: the games.json's)")
    ap.add_argument("--lab-ctl", default=os.environ.get("SB_LAB_CTL", "/run/sb-lab/ctl.json"),
                    help="the answer wrapper's control file (helper/dreampi_lab.py)")
    ap.add_argument("--lab-wrapper-out", default=os.environ.get("SB_LAB_OUT", "/run/sb-lab/out.jsonl"),
                    help="the answer wrapper's results file")
    ap.add_argument("--lab-peer", default=os.environ.get("SBHELPER_LAB_PEER"),
                    help="the other console's player name or its helper's id (16 hex digits; default: the one "
                         "linked peer)")
    ap.add_argument("--lab-traces", default=os.environ.get("SBHELPER_LAB_TRACES"),
                    help="S5's line traces folder (missing traces are made there from the profiles)")
    ap.add_argument("--lab-service-cmd", default=os.environ.get("SBHELPER_LAB_SERVICE_CMD"),
                    help="switches DreamPi between its own service and the lab wrapper: a command with {action} "
                         "(start or stop), e.g. 'sudo -n sh lab/dreampi_lab.sh {action}'")
    ap.add_argument("--lab-recordings", default=os.environ.get("SBHELPER_LAB_RECORDINGS"),
                    help="S6/S7's recorded inputs: <id>.lsrec files (default: recordings/ in --lab-dir)")
    ap.add_argument("--lab-capture", default=os.environ.get("SBHELPER_LAB_CAPTURE", "auto"),
                    help="a packet capture for the session: auto (tcpdump if present), off, or an interface")
    ap.add_argument("--lab-loop", type=int, metavar="N", default=int(os.environ.get("SBHELPER_LAB_LOOP", "0")),
                    help="with --debug-remote: after END, run N more sessions (both helpers need the same N)")
    return ap


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ctl"]:
        return ctl_main(argv[1:])
    here = os.path.dirname(os.path.abspath(__file__))
    a = build_parser().parse_args(argv)
    env_games = [g for g in os.environ.get("SBHELPER_GAMES", "").split(":") if g]
    logging.basicConfig(stream=sys.stdout, level=a.log_level.upper(),
                        format="%(asctime)s sbhelper %(levelname)s %(message)s")
    if not re.fullmatch(r"-1|\d\d", a.room):
        log.error("--room must be -1 or two digits")
        return 2
    sh, _, sp = a.stun.rpartition(":")
    nl_dir = os.environ.get("SBHELPER_NETLINK")
    mm = (lambda: HttpMatchmaker(a.matchmaker)) if a.matchmaker else (lambda: default_matchmaker(nl_dir))
    state = a.state_file or os.path.join(os.path.dirname(os.path.abspath(a.player_file)), "sbhelper_state.json")
    shelf = GameShelf(folders=a.games or env_games or None,
                      cache=os.path.join(os.path.dirname(os.path.abspath(state)), "sbhelper_games.json"))
    launcher = Launcher(a.mister_cmd, a.mgl_dir, a.rbf)
    try:
        links = Links(port=a.udp_port, host=a.udp_host, room=a.room, matchmaker=mm, stun=(sh, int(sp)),
                      state_file=state, lobby=a.lobby == "on")
        links.lan_ports = parse_ports(a.lan_ports)
        if a.lag_probe:
            try:
                LagProbe(a.lag_probe, 2)
            except ValueError as e:
                log.error("%s", e)
                return 2
            links.lag_probe = a.lag_probe
            log.info("lag probe: %s", a.lag_probe)
        links.lan_addr = a.lan_addr
        links.sync = a.sync
        links.ls = Lockstep(links, a.session or os.path.join(os.path.dirname(os.path.abspath(state)),
                                                             LS_SESSION_FILE))
        srv = Server(Helper(a.player_file, links, shelf, launcher, lobby_return=a.lobby_return == "on",
                            lt_log=os.path.join(os.path.dirname(os.path.abspath(state)), LT_LOG)), a.host, a.port,
                     web=(a.web_host, a.web_port, a.udp_host) if a.web_port else None)
    except OSError as e:
        log.error("cannot listen on %s:%d / UDP %d: %s", a.host, a.port, a.udp_port, e)
        return 1
    srv.status_file = os.path.join(os.path.dirname(os.path.abspath(state)), STATUS_FILE)
    srv.keep_line_s = max(0.0, a.keep_line)
    if srv.keep_line_s:
        log.info("keep-line: on, %.0f s: after LOADING the call waits for the disc to reattach, after a return to the "
                 "menu for the menu", srv.keep_line_s)
    if a.debug_keep_line_bytes and srv.keep_line_s:
        srv.keep_line_bytes = True
        log.info("keep-line bytes: on (debug): our Saturn's bytes during a keep-line wait are logged in hex")
    elif a.debug_keep_line_bytes:
        log.warning("--debug-keep-line-bytes needs --keep-line (there is no keep-line wait without it): ignored")
    srv.helper.attach_agent_notes(os.path.dirname(os.path.abspath(state)))
    if a.lab:  # lab mode hook (helper/lab_mode.py)
        sys.path.insert(0, here)
        import lab_mode
        lab_mode.attach(sys.modules[__name__], srv.helper, lab_mode.options_from_args(a, here, state))
    if a.debug_remote:
        try:
            srv.debug = DebugRemote(srv, ctl_path(state))
        except OSError as e:
            log.error("debug-remote: cannot listen on %s: %s", ctl_path(state), e)
            srv.close()
            return 1
        srv.helper.debug_caps = CAP_DEBUG
        links.debug_remote = True
        if a.lab:  # lab mode hook (helper/lab_mode.py)
            srv.debug.lab_attach, srv.debug.lab_loops = lab_mode.attach, max(0, a.lab_loop)
    elif a.lab_loop:
        log.warning("--lab-loop needs --debug-remote (the console goes back to its menu by the remote pad): ignored")
    if srv.web:
        srv.web.theme = a.page_theme
    log.info("version %d listening on %s:%d pid %d; player file %s; links on UDP %d id %s room %s; lobby %s", VERSION,
             a.host, srv.addr[1], os.getpid(), a.player_file, links.port, links.hid.hex(), a.room, a.lobby)
    log.info("games from %s; %s", ", ".join(shelf.searched()) or "(no games folder)",
             "discs load through %s" % a.mister_cmd if launcher.available() else "no %s: the player swaps discs" %
             a.mister_cmd)
    shelf.scan_async()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        srv.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        srv.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
