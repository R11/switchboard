/* nlc.h - the MiSTer NetLink daemon's AT*NL commands (Saturn_NetLink netlink/notes/front-door-contract.md).
 * Talks through saturn_io_read_raw/write_raw, so the library must be opened or connected. */

#ifndef NLC_H
#define NLC_H

#include <stdbool.h>
#include <stdint.h>

/* Frame clock, owned by main.c. */
extern uint32_t g_frames, g_fps;
void tick(void);
void tick_quiet(void);      /* clock and a pad read that never waits: the 16-byte FIFO overruns in ~5 ms */
bool before(uint32_t deadline);

typedef enum { NLC_NONE = 0, NLC_OK, NLC_ERROR, NLC_CONNECT, NLC_NO_CARRIER } nlc_result_t;

#define NLC_MAX_PEERS 4

typedef struct {
    int      state;             /* 0 unknown, 1 in data state, 2 attached, 3 present in game */
    uint32_t game;
    bool     ready;
    char     name[13];
} nlc_peer_t;

typedef struct {
    int        link, held;
    uint32_t   match;
    int        npeers;          /* groups kept, at most NLC_MAX_PEERS */
    nlc_peer_t peer[NLC_MAX_PEERS];
} nlc_status_t;

/* One command line (CR added). info gets the text after "*NLx: " if such a line came.
 * NO CARRIER is not taken as the answer; it is returned only if nothing else came in 2 s. */
nlc_result_t nlc_cmd(const char* cmd, char* info, int info_max);

/* Hayes escape with 1.3 s guard times; peer bytes and the OK are discarded. */
void nlc_escape(void);

/* Before every dial of the helper, with the library open: AT, then ATZ. Returns ATZ's result; *at_ok AT's.
 * Without ATZ a real NetLink keeps what power-on or the last program left, and connects slower. */
nlc_result_t nlc_modem_reset(bool* at_ok);

void nlc_drain(void);
bool nlc_version(void);          /* contract version 2 or later */
bool nlc_status(nlc_status_t* st);
bool nlc_get_name(char out[13]);
bool nlc_set_name(const char* name);
bool nlc_report_game(uint32_t id);  /* AT*NLG=: presence only, clears ready */
bool nlc_set_ready(bool on);         /* AT*NLR=1 / AT*NLR=0 */

/* Set when a NO CARRIER went past during the last command. */
extern bool nlc_saw_no_carrier;

#endif
