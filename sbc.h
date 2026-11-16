/* sbc.h - the switchboard's control channel to its helper (notes/design.md sections 2 and 4).
 * Talks through saturn_io_read_raw/write_raw on a call to SB_HELPER_CODE. */

#ifndef SBC_H
#define SBC_H

#include <stdbool.h>
#include <stdint.h>

#define SB_HELPER_CODE "7926"     /* plain digits only: an unconfigured #..# would be matchmaking */
#define SB_VERSION     4
#define SB_CAP_PEERS   0x00000004u
#define SB_CAP_PLAY    0x00000008u
#define SB_CAP_GAMES   0x00000010u    /* GAMES? and PICK */
#define SB_CAP_LAUNCH  0x00000020u    /* the helper loads a picked disc (MiSTer) */
#define SB_CAPS        (0x00000003u | SB_CAP_PEERS | SB_CAP_PLAY | SB_CAP_GAMES)

enum { SB_T_HELLO = 0x01, SB_T_WELCOME = 0x02, SB_T_BYE = 0x03, SB_T_SET_NAME = 0x10, SB_T_MY_GAME = 0x11,
       SB_T_POLL = 0x12, SB_T_STATE = 0x13, SB_T_TITLE_Q = 0x14, SB_T_TITLE = 0x15, SB_T_GAMES_Q = 0x16,
       SB_T_GAMES = 0x17, SB_T_PICK = 0x18, SB_T_FIND = 0x20,
       SB_T_CANCEL_FIND = 0x21, SB_T_DROP = 0x22, SB_T_READY = 0x30, SB_T_UNREADY = 0x31, SB_T_START = 0x32,
       SB_T_GO = 0x33, SB_T_GO_ACK = 0x34, SB_T_OK = 0x7E, SB_T_ERROR = 0x7F };

enum { SB_E_NONE = 0, SB_E_VERSION = 1, SB_E_BAD_NAME = 2, SB_E_NEED_HELLO = 3, SB_E_BAD_BODY = 4,
       SB_E_STORE = 5, SB_E_NO_PEER = 6, SB_E_NO_LINKS = 7, SB_E_FULL = 8, SB_E_OTHER_GAME = 9, SB_E_BUSY = 10,
       SB_E_NO_MATCH = 11, SB_E_LAUNCH = 12, SB_E_NO_ANSWER = 0x100, SB_E_CALL_ENDED = 0x101 };

/* STATE flags: a find in progress, and how the last one ended. */
enum { SB_F_FINDING = 0x01, SB_F_FIND_NONE = 0x04, SB_F_FIND_ERROR = 0x08, SB_F_FIND_KNOWN = 0x10,
       SB_F_FIND_FOUND = 0x20, SB_F_GAMES_BUSY = 0x40 };

/* Where a peer is; SWITCHING: it picked `game` and is changing discs. */
enum { SB_W_CONNECTING = 0, SB_W_MENU = 1, SB_W_WITH_ME = 2, SB_W_WITH_OTHER = 3, SB_W_AWAY = 4, SB_W_LOST = 5,
       SB_W_GONE = 6, SB_W_SWITCHING = 7 };

enum { SB_ROLE_WAIT = 0, SB_ROLE_JOIN = 1, SB_ROLE_AUTO = 2, SB_ROLE_DIRECT = 3 };

#define SB_MAX_PEERS 6

typedef struct {
    uint8_t  idx, where;
    uint32_t game;
    uint8_t  i_ready, they_ready;    /* we chose to start this game with them / they chose us */
    char     name[13];
} sb_peer_t;

typedef struct {
    uint8_t   flags;
    int       n;
    sb_peer_t peer[SB_MAX_PEERS];
} sb_state_t;

/* Both players chose: the helper's roles and seed for this game. */
typedef struct {
    uint8_t  idx, master;
    uint32_t game, seed;
    char     name[13];
} sb_start_t;

#define SB_MAX_GAMES 16
#define SB_GAME_HERE 0x01            /* the disc is in the helper's games folder */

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

/* Why the last request failed: an SB_E_* (helper ERROR code, no answer, or the call ended). */
extern int sbc_error;

/* The helper's caps from its WELCOME, and the game it was relaying when we re-attached (0: none). */
extern uint32_t sbc_helper_caps, sbc_patch_was;

/* 1.2 s of silence then 8 x A5: the re-attach marker, sent before HELLO on a call left up. */
void sbc_reattach_marker(void);

/* HELLO -> WELCOME; name_out gets the stored name ("" if none). */
bool sbc_hello(uint32_t game, const char* title, char name_out[13]);
bool sbc_set_name(const char* name);
bool sbc_my_game(uint32_t game, const char* title);
/* 0: failed; 1: *st is the helper's STATE; 2: *start is a START (answer it with sbc_go). */
int  sbc_poll(sb_state_t* st, sb_start_t* start);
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
/* -1: refused or no answer; 0: announced to peers (swap the disc yourself); 1: the helper is loading it. */
int  sbc_pick(uint32_t game);
/* GO -> GO_ACK: after true, the call is relayed raw to the peer. */
bool sbc_go(uint8_t idx, uint32_t game);

#endif
