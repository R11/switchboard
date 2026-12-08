/* nlc.h - modem command lines (AT, ATZ, ATH0, the Hayes escape) on the open link.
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

/* One command line (CR added). info gets the text after "*NLx: " if such a line came.
 * NO CARRIER is not taken as the answer; it is returned only if nothing else came in 2 s. */
nlc_result_t nlc_cmd(const char* cmd, char* info, int info_max);
/* The same; text (if not 0) also gets every line the modem sent until the answer, each ending in '\n', cut to fit. */
nlc_result_t nlc_cmd_text(const char* cmd, char* info, int info_max, char* text, int text_max);

/* Hayes escape with 1.3 s guard times; peer bytes and the OK are discarded. */
void nlc_escape(void);

/* Before every dial of the helper, with the library open: AT until OK (at most NLC_AT_WAIT_SECS), then ATZ.
 * Returns ATZ's result; *at_ok whether AT got its OK. Without ATZ a real NetLink keeps what power-on or the last
 * program left, and connects slower; right after a hang-up it can miss the first AT. */
#define NLC_AT_WAIT_SECS 12u
nlc_result_t nlc_modem_reset(bool* at_ok);

void nlc_drain(void);

/* Set when a NO CARRIER went past during the last command. */
extern bool nlc_saw_no_carrier;

#endif
