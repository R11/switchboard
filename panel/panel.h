/* panel.h - the online panel: the lobby's players and rooms, asks and invites, and the games to start.
 * Portable C on top of sbc.c: the program owns the call and the screen, the panel owns the lobby.
 * Used by the lobby disc (lobby/) and meant for the Satiator menu's Online panel. */

#ifndef PANEL_H
#define PANEL_H

#include <stdint.h>

#include "sbc.h"

/* Pressed edges for panel_input. */
enum { PANEL_UP = 0x01, PANEL_DOWN = 0x02, PANEL_LEFT = 0x04, PANEL_RIGHT = 0x08,
       PANEL_A = 0x10, PANEL_B = 0x20, PANEL_C = 0x40, PANEL_START = 0x80,
       PANEL_QUIT = 0x200,            /* A+B+C+Start held together: the program sees held buttons, the panel edges */
       PANEL_X = 0x400, PANEL_Y = 0x800 };

/* Text colours: list ink, a greyed row, and caption text (on the title bar and the back screen). */
enum { PANEL_INK = 0, PANEL_GREY = 1, PANEL_CAPTION = 2 };

#define PANEL_ROW_W    31             /* characters in a list row */
#define PANEL_MAX_ROWS 64
#ifndef SB_FRONT_AETHER
#define PANEL_LIST_X   32             /* the list's first character; the cursor glyph sits 16 pixels left */
#define PANEL_LIST_Y   24
#define PANEL_LIST_ROWS 23            /* 8-pixel rows between the caption and the footer */
#define PANEL_LIST_PITCH 8            /* a row's height */
#define PANEL_WIN_X    8              /* the list's window */
#define PANEL_WIN_Y    8
#define PANEL_WIN_W    304
#define PANEL_WIN_H    216
#else                                 /* the switchboard image: the window inside a TV's title-safe area (x 16..303, y 12..211) */
#define PANEL_LIST_X   36
#define PANEL_LIST_Y   34
#define PANEL_LIST_ROWS 18
#define PANEL_LIST_PITCH 9            /* the 8x8 font and a line between rows */
#define PANEL_WIN_X    16
#define PANEL_WIN_Y    14
#define PANEL_WIN_W    288
#define PANEL_WIN_H    196
#endif
#define PANEL_CAPTION_MAX 48          /* a progress caption breaks under its bar, so it may be longer than a row */

typedef struct {
    uint8_t  kind, grey;
    uint32_t arg;
    char     text[PANEL_ROW_W + 1];
#ifdef SB_FRONT_AETHER
    uint8_t  mark, dot;       /* a member row: where its mark ("HOST", "READY") starts in text (0: none); PANEL_DOT_* */
    uint16_t ping;            /* a member row's round trip, ms (SB_PING_NONE: unknown) */
#endif
} panel_row_t;

/* (the switchboard image) a member row's state, as Aether's room colours it; PANEL_DOT_ROW: not a member row */
enum { PANEL_DOT_ROW, PANEL_DOT_PLAIN, PANEL_DOT_HOST, PANEL_DOT_READY, PANEL_DOT_PLAYING, PANEL_DOT_OUT };

/* (the switchboard image) A status card in place of a window (a program whose panel_draw_t has `card`): the busy and message
 * screens, and panel_start_only's wait line. Any field may be NULL. The program lays it out (fits, wraps, centres). */
enum { PANEL_CARD_BUSY, PANEL_CARD_MESSAGE, PANEL_CARD_START };
typedef struct {
    uint8_t     kind;
    const char* title;        /* the game */
    const char* status;       /* the step, or a message's text */
    const char* detail;       /* a quieter line: who it waits for */
    const char* hint;         /* the buttons */
} panel_card_t;

/* (the switchboard image) Aether's own screens, drawn whole by the program: a Lite disc's room and the name keyboard. */
enum { PANEL_KEY_A, PANEL_KEY_B, PANEL_KEY_C, PANEL_KEY_X, PANEL_KEY_Y, PANEL_KEY_Z, PANEL_KEY_R, PANEL_KEY_S };
enum { PANEL_TONE_PLAIN, PANEL_TONE_GREEN, PANEL_TONE_RED, PANEL_TONE_DIM };
typedef struct { uint8_t key, tone; char label[20]; } panel_hint_t;
#define PANEL_HINTS 7

#define PANEL_LSEATS 12                /* Aether's OM_SEATS_MAX */
enum { PANEL_LC_NONE, PANEL_LC_SEAT, PANEL_LC_WAIT, PANEL_LC_PLACE, PANEL_LC_PRIV, PANEL_LC_DELAY };   /* the cursor */
enum { PANEL_LG_NEXT, PANEL_LG_WATCH, PANEL_LG_INVITED };     /* a place's group: the wait line, watching, invited */
enum { PANEL_LDL_NONE, PANEL_LDL_ACTS, PANEL_LDL_LEAVE, PANEL_LDL_COUNT };
typedef struct { char name[13]; uint8_t taken, dot, mine; uint16_t ping; } panel_lseat_t;
typedef struct { char name[13]; uint8_t group, mine; uint16_t ping; } panel_lplace_t;
typedef struct {
    const char*    game;
    char           host[13], you[16], news[48];   /* news: the line under the chips ("" : the YOU chip there) */
    uint8_t        in_room, players, seats, priv, dmode, is_host, n_place;
    panel_lseat_t  seat[PANEL_LSEATS];
    panel_lplace_t place[SB_ROOM_ROWS];            /* the wait line in its order, then watching, then invited */
    const char*    wait;                           /* the waiting area's button; NULL: none */
    uint8_t        cur, cur_arg;                   /* PANEL_LC_*; the seat or place */
    uint8_t        dl, dl_sel, n_opt;              /* PANEL_LDL_* */
    char           dl_title[40], dl_line[48];
    const char*    opt[4];
    char           count[2][48];                   /* PANEL_LDL_COUNT: the seats, two lines */
    uint8_t        watching;                       /* PANEL_LDL_COUNT: we have no seat */
    panel_hint_t   hint[PANEL_HINTS];
    uint8_t        n_hint;
} panel_lroom_t;

extern const char panel_keys[];        /* the name keyboard: 1-0, A-J, K-T, U-Z _ (10, 10, 10, 7), then < > Delete Done */
enum { PANEL_KEY_LT = 37, PANEL_KEY_GT, PANEL_KEY_DEL, PANEL_KEY_DONE, PANEL_KEY_N };
typedef struct {
    const char*  crumb;
    const char*  title;
    char         edit[13];
    uint8_t      cur, key, valid;                  /* the cursor in edit; the key with the ring; Done takes it */
    panel_hint_t hint[4];
    uint8_t      n_hint;
} panel_lname_t;

/* The program's screen, in 320x224 pixels. One window per screen; begin..end brackets a whole screen. */
typedef struct {
    void* user;
    void (*begin)(void* u);
    void (*window)(void* u, int x, int y, int w, int h);       /* filled box with a bevel and a title bar */
    void (*text)(void* u, int x, int y, int colour, const char* s);
    /* rows[0..n) at (x, y + PANEL_LIST_PITCH i); cursor: the row with the cursor glyph at x - 16, or -1 */
    void (*list)(void* u, int x, int y, const panel_row_t* rows, int n, int cursor);
    void (*end)(void* u);
#ifdef SB_FRONT_AETHER
    void (*card)(void* u, const panel_card_t* c);              /* NULL: the busy and message screens are windows */
    void (*room)(void* u, const char* game, const char* line); /* our room's head, before its list; NULL: none */
    void (*lroom)(void* u, const panel_lroom_t* r);            /* a Lite disc's room, the whole screen; NULL: the list */
    void (*lname)(void* u, const panel_lname_t* n);            /* the name keyboard; NULL: the list */
#endif
} panel_draw_t;

/* What only the program knows. Any hook may be NULL. */
typedef struct {
    void* user;
    const char* (*title)(void* u, uint32_t id);       /* its own title for a game, else NULL */
    const char* (*missing)(void* u, uint32_t id);     /* why it cannot load this game here, else NULL */
    int         (*rescan)(void* u);                   /* "Look for games again" (0: failed); NULL: no such row */
    const char* no_games;                             /* the line under an empty game list */
    const char* footer;                               /* under the window, right of the button hints: a short version */
    uint8_t     loads_discs;                          /* the program mounts picks itself, on LOAD */
    uint8_t     can_leave;                            /* a Back row and B close the panel */
    uint8_t     back_to_lobby;                        /* a game disc: "Back to lobby" when the helper has the disc */
    uint8_t     can_rename;                           /* "Change your name": 1 PANEL_EV_RENAME, 2 the panel's own editor */
    const char* exit_row;                             /* a row that leaves this program (PANEL_EV_EXIT) off a MiSTer */
    const char* const* offline_rows;                  /* the program's own calls while not online (PANEL_EV_OFFLINE) */
    uint8_t     n_offline_rows;
    uint32_t    only_game;                            /* a disc with no menu to go back to (Lite): its game alone */
} panel_host_t;

/* PANEL_S_LOBBY is the first screen: with rooms, the room list; Players, Games and More open from it. */
enum { PANEL_S_LOBBY, PANEL_S_PLAYER, PANEL_S_ASK, PANEL_S_MESSAGE, PANEL_S_BUSY,
       PANEL_S_ROOM, PANEL_S_RJOIN, PANEL_S_RGAMES, PANEL_S_MEMBER, PANEL_S_INVITE, PANEL_S_CONFIRM, PANEL_S_NAME,
       PANEL_S_PLAYERS, PANEL_S_GAMES, PANEL_S_MORE };

/* What the Accept/Decline prompt (PANEL_S_ASK) answers. */
enum { PANEL_P_ASK, PANEL_P_INVITE, PANEL_P_REQUEST, PANEL_P_STUCK };

/* A program whose panel shows rooms adds this to its HELLO caps (the helper also learns it from ROOMS?). */
#define PANEL_CAPS SB_CAP_ROOMS

/* panel_input's answer: what the program does next. */
enum { PANEL_EV_NONE = 0,
       PANEL_EV_LEAVE,        /* Back: close the panel */
       PANEL_EV_CALL,         /* "Call the helper again" */
       PANEL_EV_POLL,         /* a request went in: poll now */
       PANEL_EV_LOADING,      /* the helper is loading panel_loading()'s disc: this console resets */
       PANEL_EV_ACCEPTED,     /* we accepted an ask: open the panel if it is closed */
       PANEL_EV_RENAME,       /* "Change your name": the program asks for one, then panel_set_online */
       PANEL_EV_NAMED,        /* the panel's own editor: set panel_name(); then panel_set_online */
       PANEL_EV_EXIT,         /* host->exit_row */
       PANEL_EV_OFFLINE,      /* host->offline_rows[p->offline_pick] */
       PANEL_EV_RETURN };     /* panel_start_only: the start ended or was left; back to the menu that booted us */

typedef struct {
    const panel_host_t* host;

    int         online;       /* on a lobby helper's call */
    const char* status;       /* the program's line while not online */
    char        me[13];
    sb_state_t  st;
    sb_games_t  games;
    int         have_st, have_games;
    uint8_t     page, touched;
    sb_start_t  start;        /* panel_poll 2 */
    sb_load_t   load;         /* panel_poll 3 */

    struct { uint32_t id; char title[25]; } learnt[8];
    int         n_learnt;

    int         rooms_on;     /* the helper has rooms (SB_CAP_ROOMS) */
    sb_rooms_t  rooms;
    sb_room_t   room;         /* ours; room.handle 0: not in one */
    int         have_rooms, have_room;
    uint8_t     sel_room, sel_member, prompt, prompt_arg, opening;
    uint32_t    invited, requested;   /* prompts raised once: by room handle, by member idx */
    uint8_t     stuck_asked;          /* the host was asked about consoles that did not load, this time */
    uint8_t     expand;               /* the room shows every seat, not "+ N open seats" */
    uint8_t     follow;               /* the member (idx + 1) the room's cursor follows after our own move */
    uint8_t     cf_kind, cf_cancel;   /* a confirm: the row it does, and whether the cursor starts on Cancel */
    uint32_t    cf_arg, cf_arg2;
    char        cf_q[40], cf_yes[PANEL_ROW_W + 1], cf_info[2][PANEL_ROW_W + 1];
    char        edit[13];             /* the name editor */
    uint8_t     edit_pos, key;        /* key: the Aether keyboard's (SB_FRONT_AETHER) */
    uint8_t     ldl, ldl_sel, lact[4], n_lact, lact_seat, lact_idx, lmove;   /* a Lite room's popup (PANEL_LDL_*);
                                                                             * lmove: member idx + 1 the host seats */
    uint8_t     offline_pick;
    uint8_t     start_only;           /* panel_start_only: 1 waiting, 2 the start is over (PANEL_EV_RETURN next) */

    int         screen, stack[4], stack_sel[4], stack_kind[4], depth;
    uint32_t    stack_arg[4];
    panel_row_t row[PANEL_MAX_ROWS];
    panel_row_t view[PANEL_LIST_ROWS];   /* what panel_draw shows: a pinned status, then the scrolled rows */
    int         n, sel, top;
    uint8_t     want_kind, peer, ask_peer;
    uint32_t    want_arg, asked, loading, loaded, put_in;
    char        caption[PANEL_CAPTION_MAX], msg_title[32], msg[100];
    int         dirty;        /* the screen changed since the last panel_draw */
} panel_t;

void panel_init(panel_t* p, const panel_host_t* host);
/* The call: online once a lobby helper (caps SB_CAP_LOBBY) answered HELLO; status says why not. */
void panel_set_online(panel_t* p, int online, const char* status, const char* my_name);
/* POLL, every page: 0 failed (sbc_error), 1 STATE, 2 a START in p->start, 3 a LOAD in p->load. Run it
 * at least every 2 s on the call; it raises an ask over any screen. */
int  panel_poll(panel_t* p);
int  panel_input(panel_t* p, unsigned pressed);
void panel_draw(panel_t* p, const panel_draw_t* d);

void panel_message(panel_t* p, const char* title, const char* msg);   /* any button dismisses it */
void panel_busy(panel_t* p, const char* caption);                     /* NULL: back to the lobby */
int  panel_asking(const panel_t* p);         /* the Accept/Decline prompt is up */
uint32_t panel_loading(const panel_t* p);    /* the disc a helper is loading here (0: none) */
const char* panel_name(const panel_t* p);    /* the name the panel's editor finished with (PANEL_EV_NAMED) */
void panel_rename(panel_t* p);               /* opens the panel's name editor over the current screen */
/* A disc booted for its room's start with a menu to go back to: only a wait line, never the lobby or the room.
 * panel_input then answers PANEL_EV_RETURN once the start is cancelled or gone, or on PANEL_QUIT. */
void panel_start_only(panel_t* p, int on);
const char* panel_title(panel_t* p, uint32_t id);

#endif
