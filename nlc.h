/* nlc.h - the MiSTer NetLink daemon's AT*NL commands (Saturn_NetLink netlink/notes/front-door-contract.md).
 * Talks through saturn_io_read_raw/write_raw, so the library must be opened or connected. */

#ifndef NLC_H
#define NLC_H

#include <stdbool.h>
#include <stdint.h>

/* Frame clock, owned by main.c. */
extern uint32_t g_frames, g_fps;
void tick(void);
void tick_quiet(void);      /* clock only: the 16-byte FIFO overruns in ~5 ms at line rate */
bool before(uint32_t deadline);

typedef enum { NLC_NONE = 0, NLC_OK, NLC_ERROR, NLC_CONNECT, NLC_NO_CARRIER } nlc_result_t;

typedef struct {
    int      link, held, peer;
    uint32_t peer_game, match;
    char     peer_name[13];
} nlc_status_t;

/* One command line (CR added). info gets the text after "*NLx: " if such a line came. */
nlc_result_t nlc_cmd(const char* cmd, char* info, int info_max);

/* Hayes escape with 1.3 s guard times; peer bytes and the OK are discarded. */
void nlc_escape(void);

void nlc_drain(void);
bool nlc_version(void);
bool nlc_status(nlc_status_t* st);
bool nlc_get_name(char out[13]);
bool nlc_set_name(const char* name);
bool nlc_report_game(uint32_t id);
bool nlc_last_game(uint32_t* id);   /* AT*NLG?: what this Saturn last reported, kept by the daemon */

/* Set when a NO CARRIER went past during the last command. */
extern bool nlc_saw_no_carrier;

#endif
