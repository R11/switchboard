/* sbc.h - the switchboard's control channel to its helper (notes/design.md sections 2 and 4).
 * Talks through saturn_io_read_raw/write_raw on a call to SB_HELPER_CODE. */

#ifndef SBC_H
#define SBC_H

#include <stdbool.h>
#include <stdint.h>

#define SB_HELPER_CODE "7926"     /* plain digits only: an unconfigured #..# would be matchmaking */
#define SB_VERSION     5
/* The UART divisor (8: 14400) of every disc and of the menu that dials: the NetLink locks its DTE rate at the dial,
 * and a disc re-attaching at another divisor garbles every byte. */
#define SB_UART_DIVISOR 8
#define SB_CAP_PEERS   0x00000004u
#define SB_CAP_PLAY    0x00000008u
#define SB_CAP_GAMES   0x00000010u    /* GAMES? and PICK */
#define SB_CAP_LAUNCH  0x00000020u    /* the helper loads a picked disc (MiSTer) */
#define SB_CAP_LOBBY   0x00000040u    /* ASK/ANSWER/ONLINE; STATE pages with a trailer */
#define SB_CAP_MENU    0x00000080u    /* helper: takes MY_GAMES and LOADING, sends LOAD */
#define SB_CAP_LOADS_DISCS 0x00000100u /* client: mounts images itself (a Satiator menu); never in SB_CAPS */
#define SB_CAP_ROOMS   0x00000200u    /* helper: ROOMS?, ROOM?, ROOM_DO; client: it shows rooms (never in SB_CAPS) */
#define SB_CAP_LOBBY_DISC 0x00000400u /* helper: PICK of SB_PICK_LOBBY loads the lobby disc here */
#define SB_CAP_SAVE    0x00000800u    /* SAVE_PUT and SAVE? (a lockstep session's shared save); client: it sends one */
#define SB_CAP_MENU_RETURN 0x00002000u /* client: a game disc that takes LOAD of SB_PICK_LOBBY (back to its menu) */
#define SB_CAP_PINGS   0x00004000u    /* client: STATE / ROOM add each row's ping, ROOM the Ready mask, the start's ms */
#define SB_CAP_DEBUG   0x00010000u    /* helper: it may send PAD (--debug-remote); client: it merges PAD into its pad */
#define SB_CAP_KEEP_LINE 0x00020000u  /* helper: sbc_bye(SB_BYE_KEEP) keeps the call for the menu: send no ATH0 */
#define SB_CAP_UNATTENDED 0x00040000u /* client: nobody is at its pads (a test card driven remotely): never idle */
#define SB_CAP_ROSTER  0x00080000u    /* POLL says the roster gen held; STATE then sends no rows while it stands */
#define SB_BYE_KEEP    2              /* BYE reason: back to the menu, which re-attaches on this call */
#define SB_PICK_LOBBY  0xFFFFFFFFu
#define SB_CAPS (0x00000003u | SB_CAP_PEERS | SB_CAP_PLAY | SB_CAP_GAMES | SB_CAP_LOBBY | SB_CAP_ROSTER | SB_CAP_DEBUG)

enum { SB_T_HELLO = 0x01, SB_T_WELCOME = 0x02, SB_T_BYE = 0x03, SB_T_SET_NAME = 0x10, SB_T_MY_GAME = 0x11,
       SB_T_POLL = 0x12, SB_T_STATE = 0x13, SB_T_TITLE_Q = 0x14, SB_T_TITLE = 0x15, SB_T_GAMES_Q = 0x16,
       SB_T_GAMES = 0x17, SB_T_PICK = 0x18, SB_T_MY_GAMES = 0x19, SB_T_LOADING = 0x1A, SB_T_FIND = 0x20,
       SB_T_CANCEL_FIND = 0x21, SB_T_DROP = 0x22, SB_T_READY = 0x30, SB_T_UNREADY = 0x31, SB_T_START = 0x32,
       SB_T_GO = 0x33, SB_T_GO_ACK = 0x34, SB_T_ASK = 0x35, SB_T_ANSWER = 0x36, SB_T_ONLINE = 0x37,
       SB_T_LOAD = 0x38, SB_T_ROOMS_Q = 0x40, SB_T_ROOMS = 0x41, SB_T_ROOM_Q = 0x42, SB_T_ROOM = 0x43,
       SB_T_ROOM_DO = 0x44, SB_T_SAVE_PUT = 0x45, SB_T_SAVE_Q = 0x46, SB_T_SAVE = 0x47, SB_T_PAD = 0x60,
       SB_T_OK = 0x7E, SB_T_ERROR = 0x7F };
enum { SB_SAVE_OWN = 2 };   /* SAVE's has: the shared save is this console's (1: another's) */

enum { SB_E_NONE = 0, SB_E_VERSION = 1, SB_E_BAD_NAME = 2, SB_E_NEED_HELLO = 3, SB_E_BAD_BODY = 4,
       SB_E_STORE = 5, SB_E_NO_PEER = 6, SB_E_NO_LINKS = 7, SB_E_FULL = 8, SB_E_OTHER_GAME = 9, SB_E_BUSY = 10,
       SB_E_NO_MATCH = 11, SB_E_LAUNCH = 12, SB_E_NOT_PARTNER = 13, SB_E_NOT_PLAYABLE = 14,
       SB_E_NOT_HOST = 15, SB_E_NO_ROOM = 16, SB_E_PRIVATE = 17, SB_E_PLAYING = 18, SB_E_NO_GAME = 19,
       SB_E_NOBODY = 20, SB_E_SEAT = 21, SB_E_STARTING = 22,
       SB_E_NO_ANSWER = 0x100, SB_E_CALL_ENDED = 0x101, SB_E_PENDING = 0x102 };

/* STATE flags: a find in progress, and how the last one ended. */
enum { SB_F_FINDING = 0x01, SB_F_FIND_NONE = 0x04, SB_F_FIND_ERROR = 0x08, SB_F_FIND_KNOWN = 0x10,
       SB_F_FIND_FOUND = 0x20, SB_F_GAMES_BUSY = 0x40 };

/* Where a peer is; SWITCHING: it picked `game` and is changing discs. */
enum { SB_W_CONNECTING = 0, SB_W_MENU = 1, SB_W_WITH_ME = 2, SB_W_WITH_OTHER = 3, SB_W_AWAY = 4, SB_W_LOST = 5,
       SB_W_GONE = 6, SB_W_SWITCHING = 7, SB_W_LOADING = 8, SB_W_IDLE = 9, SB_W_RETURNING = 10 };

/* Row flags: ours toward a peer (i_ready), and theirs toward us (they_ready). */
enum { SB_R_ASKED = 0x01, SB_R_PARTNER = 0x02, SB_R_READY = 0x04 };
enum { SB_R_THEY_ASKED = 0x01, SB_R_DECLINED = 0x02, SB_R_THEY_READY = 0x04 };

/* What our lobby is doing (STATE trailer). */
enum { SB_LB_OFF = 0, SB_LB_LOOKING = 1, SB_LB_IN = 2, SB_LB_IDLE_LEFT = 3, SB_LB_OFFLINE = 4, SB_LB_FULL = 5,
       SB_LB_GONE_LEFT = 6 };

enum { SB_ROLE_WAIT = 0, SB_ROLE_JOIN = 1, SB_ROLE_AUTO = 2, SB_ROLE_DIRECT = 3 };

#define SB_MAX_PEERS 20
#define SB_PAGE      5                /* STATE rows per POLL */

typedef struct {
    uint8_t  idx, where;
    uint32_t game;
    uint8_t  i_ready, they_ready;    /* we chose to start this game with them / they chose us */
    char     name[13];
    uint16_t ping;                   /* the round trip to its helper, ms; SB_PING_NONE: unknown */
} sb_peer_t;
#define SB_PING_NONE 0xFFFFu

typedef struct {
    uint8_t   flags;
    int       n;                     /* the helper's total; rows not yet paged in have idx 0 */
    uint8_t   lobby, partner, want_flags, games_gen;  /* partner: its idx (0: none); want_flags 1: loading here */
    uint32_t  want;                  /* the game we and the partner start next (0: none) */
    sb_peer_t peer[SB_MAX_PEERS];
    uint8_t   roster_gen, roster_hello, pass_gen;   /* SB_CAP_ROSTER: the rows' gen (0: none), on which HELLO */
} sb_state_t;

/* START's master byte for a lockstep session: the seed then carries the seats (helper LS_MAGIC). */
#define SB_LOCKSTEP 2

/* Both players chose: the helper's roles and seed for this game. */
typedef struct {
    uint8_t  idx, master;
    uint32_t game, seed;
    char     name[13];
    uint32_t seed2;                  /* lockstep: the session's game seed, after the name (0: an older helper) */
} sb_start_t;

#define SB_MAX_GAMES 24
#define SB_GAME_HERE 0x01            /* the disc is in the helper's online folder */
#define SB_GAME_THEIRS 0x02          /* ... and in the partner's */
#define SB_GAME_PLAYABLE 0x04        /* both can play it */
#define SB_GAME_OTHER_VERSION 0x08   /* the side without it has the same title as another game id */

typedef struct {
    uint32_t id;
    uint8_t  flags;
    char     title[25];
} sb_game_t;

typedef struct {
    uint8_t   gen, flags;            /* flags: SB_F_GAMES_BUSY while the helper reads its folder */
    int       n;
    sb_game_t game[SB_MAX_GAMES];
} sb_games_t;

/* ---- rooms (helpers with SB_CAP_ROOMS) ---- */

/* Room flags (ROOMS entries and ROOM's head). */
enum { SB_RF_PRIVATE = 0x01, SB_RF_PLAYING = 0x02, SB_RF_MINE = 0x04, SB_RF_HOST = 0x08, SB_RF_INVITED = 0x10 };
/* Member flags (ROOM rows). */
enum { SB_M_NO_GAME = 0x01, SB_M_HOST = 0x02, SB_M_WANTS = 0x04, SB_M_DETACHED = 0x08, SB_M_LOST = 0x10,
       SB_M_OLD = 0x20, SB_M_LOADING = 0x40, SB_M_LOADED = 0x80 };
/* Our room's start (ROOM's page trailer). */
enum { SB_PH_IDLE = 0, SB_PH_LOADING = 1, SB_PH_WAITING = 2, SB_PH_PLAYING = 3 };
#define SB_SEAT_NONE    0xFF          /* watching (or: no seat) */
#define SB_SEAT_INVITED 0xFE          /* a ROOM row for an invite not yet answered */
/* ROOM_DO ops: a and b as in notes/design.md; peer idx 0 is this console. */
enum { SB_RO_CREATE = 1, SB_RO_JOIN = 2, SB_RO_LEAVE = 3, SB_RO_INVITE = 4, SB_RO_ANSWER = 5, SB_RO_GAME = 6,
       SB_RO_PRIVATE = 7, SB_RO_SEAT = 8, SB_RO_REQUEST = 9, SB_RO_GRANT = 10, SB_RO_START = 11, SB_RO_DECIDE = 12,
       SB_RO_END = 13, SB_RO_KICK = 14, SB_RO_DELAY = 16, SB_RO_WAIT = 17, SB_RO_UNWAIT = 18,
       SB_RO_READY = 19, SB_RO_UNREADY = 20 };   /* Ready only shows: Start does not wait for it */
/* The room's input delay mode (ROOM's tail; SB_RO_DELAY's a). */
enum { SB_DM_ADAPTIVE = 0, SB_DM_FIXED = 1, SB_DM_BREAKS = 2, SB_DM_COUNT = 3, SB_DM_NONE = 0xFF };
/* SB_RO_DECIDE's a, while the start waits for consoles that did not load. */
enum { SB_DEC_GO = 1, SB_DEC_WAIT = 2, SB_DEC_CANCEL = 3 };

#define SB_MAX_ROOMS 8
#define SB_ROOM_IDX  16
#define SB_ROOM_ROWS 24
#define SB_NEWS_MAX  40

typedef struct {
    uint8_t  handle, flags, seats, taken, members, host, n_idx;   /* host: its peer idx, 0 = us */
    uint32_t game;
    uint8_t  idx[SB_ROOM_IDX];                                     /* the members' peer idx (0 = us) */
    char     host_name[13];
} sb_room_entry_t;

typedef struct {
    uint8_t         gen;
    int             n;
    sb_room_entry_t room[SB_MAX_ROOMS];
} sb_rooms_t;

typedef struct {
    uint8_t idx, seat, flags, req;    /* seat: 0-based, SB_SEAT_NONE watching, SB_SEAT_INVITED; req: seat asked for */
    uint8_t line;                     /* its place in the wait line (1: next), 0: not waiting */
    char    name[13];
    uint16_t ping;                    /* ms, SB_PING_NONE: unknown (ours, the invited, a helper that sends none) */
    uint8_t ready;                    /* 1: Ready (SB_RO_READY); sb_room_t.n_ready 0: a helper without it */
} sb_member_t;

typedef struct {
    uint8_t     gen, handle, flags, seats, my_seat, host, note;   /* handle 0: not in a room; note: a refusal */
    uint8_t     phase, used;          /* the start (SB_PH_*); the seats the game uses (the rest sit out) */
    uint8_t     news_seq;             /* what just happened in the room ("R11 left - BOT6 is host now"); 0: none */
    char        news[SB_NEWS_MAX + 1];
    uint8_t     next;                 /* the member who becomes host if the host leaves (peer idx; FF none) */
    uint8_t     dmode;                /* the input delay mode (SB_DM_*; SB_DM_NONE: a helper without the setting) */
    uint8_t     n_ready;              /* the rows the ROOM tail gave a Ready bit (0: an older helper, or no CAP_PINGS) */
    uint32_t    game;
    int         n;
    sb_member_t row[SB_ROOM_ROWS];    /* seated in seat order, then watching, then invited */
} sb_room_t;

/* LOAD (menu clients): mount `game` now; why 1: our own pick, 2: the partner's; game SB_PICK_LOBBY: we left a game,
 * back to the menu that launched this disc (a client with SB_CAP_MENU_RETURN). */
typedef struct {
    uint32_t game;
    uint8_t  why;
    char     title[25], partner[13];
} sb_load_t;

/* A menu that keeps drawing sets sbc_step: a request then waits one try (g_fps frames) at most, and one left
 * unanswered with tries to spare fails with SB_E_PENDING; the same request (type and body) made next resends it with
 * its seq, the tries it had left. Any other request forgets it. Off (the default), or a body over 40 bytes
 * (sbc.c's PEND_MAX, e.g. SAVE_PUT's pieces): every try in one call. */
extern bool sbc_step;

/* Why the last request failed: an SB_E_* (helper ERROR code, no answer, or the call ended). */
extern int sbc_error;

/* The helper's caps from its WELCOME, and the game it was relaying when we re-attached (0: none). */
extern uint32_t sbc_helper_caps, sbc_patch_was;
/* A start agreed with the partner, waiting for this disc (WELCOME, version 5): game 0 when none. */
extern uint32_t sbc_pending_game;
extern char     sbc_pending_name[13];

/* 1.2 s of silence then 8 x A5: the re-attach marker, sent before HELLO on a call left up. */
void sbc_reattach_marker(void);

/* HELLO -> WELCOME; name_out gets the stored name ("" if none). */
bool sbc_hello(uint32_t game, const char* title, char name_out[13]);
/* The same for any client: a menu client adds SB_CAP_LOADS_DISCS. */
bool sbc_hello_as(uint32_t caps, int tries, uint32_t game, const char* title, char name_out[13]);
/* sbc_hello_as plus the disc ids after the title: disc[0] the game's files (the payload on), disc[1] all of
 * XBAND.BIN. Helpers before them ignore the extra bytes. */
bool sbc_hello_disc(uint32_t caps, int tries, uint32_t game, const char* title, const uint32_t disc[2],
                    char name_out[13]);
/* CRC-32 (zlib's) of n bytes, 0 taken as 1: the helper reads 0 as no id. */
uint32_t sbc_disc_id(const uint8_t* p, uint32_t n);
bool sbc_set_name(const char* name);
bool sbc_my_game(uint32_t game, const char* title);
/* 0: failed; 1: *st holds the helper's STATE (rows from start); 2: *start is a START (answer it with sbc_go).
 * touched: a button was pressed since the last POLL (the helper's idle timer). Returns the next page's start in *next.
 * *st must be what the last call left (or zeroed): with SB_CAP_ROSTER on both sides, unchanged rows are not resent. */
int  sbc_poll(sb_state_t* st, sb_start_t* start, uint8_t page, bool touched, uint8_t* next);
/* As sbc_poll, plus 3: *load holds a LOAD (only a client with SB_CAP_LOADS_DISCS is sent one). */
int  sbc_poll_menu(sb_state_t* st, sb_start_t* start, sb_load_t* load, uint8_t page, bool touched, uint8_t* next);
void sbc_bye(uint8_t reason);

/* FIND in the helper's default room; addr ("#10*0*0*22#" or "10.0.0.22[:port]") for SB_ROLE_DIRECT only. */
bool sbc_find(uint8_t role, const char* addr);
bool sbc_cancel_find(void);
bool sbc_drop(uint8_t idx);                  /* 0xFF: everyone */
bool sbc_title(uint32_t game, char out[25]);   /* "" when no peer has told the helper */
bool sbc_ready(uint8_t idx, uint32_t game);
bool sbc_unready(void);
/* The helper's games list, every page. */
bool sbc_games(sb_games_t* out);
/* -1: refused or no answer; 0: announced to peers (swap the disc yourself); 1: the helper is loading it;
 * 2: it is this disc and the partner's helper starts it with us; 3: a LOAD follows (SB_CAP_LOADS_DISCS). */
int  sbc_pick(uint32_t game);
bool sbc_ask(uint8_t idx);                   /* ask to play, or accept their ask */
bool sbc_answer(uint8_t idx, bool yes);
bool sbc_online(bool on);
/* Helpers with SB_CAP_MENU only. MY_GAMES: every page of the list; game_at(i, &id) returns entry i's title. */
bool sbc_my_games(uint8_t gen, int total, const char* (*game_at)(int i, uint32_t* id));
bool sbc_loading(uint32_t game, bool failed);  /* mounting `game` now, or it cannot be loaded */
/* The rooms gens of the last STATE sbc_poll_menu read (a rooms helper; 0 otherwise): re-read when they change. */
extern uint8_t sbc_rooms_gen, sbc_room_gen;
extern uint8_t sbc_room_secs;         /* seconds our room's start has left (STATE), 0xFF: none */
bool sbc_rooms(sb_rooms_t* out);              /* every page of ROOMS */
bool sbc_room(sb_room_t* out);                /* our room, every page */
int  sbc_room_do(uint8_t op, uint8_t a, uint32_t b);     /* -1: refused (sbc_error); else OK's arg */
int  sbc_room_wait(bool yes);                  /* join (or leave) the wait line: SB_RO_WAIT / SB_RO_UNWAIT */
/* Our save for this disc, in pieces (n 0: there is none). Helpers with SB_CAP_SAVE. */
bool sbc_save_put(const uint8_t* save, int n);
/* The session's shared save into out: its length, or -1 when the session has none (or no answer); *own: it is this
 * console's own (we are the lockstep host). */
int  sbc_save_get(uint8_t* out, int max, bool* own);
/* PAD's body (seq u8, pad u16 in smpcpad.h's bit order, fields u8), from a control frame or the link test's LT_CTRL:
 * held for that many fields, only while the helper's WELCOME said SB_CAP_DEBUG; a repeated seq is ignored. */
void sbc_pad_in(const uint8_t* body, int n);
/* The buttons PAD holds at `frame` (0: none): OR them into every pad read. */
uint16_t sbc_remote_pad(uint32_t frame);
/* GO -> GO_ACK: after true, the call is relayed raw to the peer. */
bool sbc_go(uint8_t idx, uint32_t game);

#endif
