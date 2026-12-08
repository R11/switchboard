/* lab.h - lab mode (notes/lab-interface.md): what the link test's main.c calls. Nothing here runs until the helper's
 * first IDENT; before it the link test is unchanged. */

#ifndef LAB_H
#define LAB_H

#include <stdbool.h>
#include <stdint.h>

extern bool lab_on;                 /* the first IDENT came: lab mode runs (knobs locked) */
extern bool lab_stamped;            /* a LINE step sends B5 in place of B1 */

/* LT_GO's tail after the dial settings: lab ver, lab caps, lsnet wire, build id. Returns bytes written. */
int  lab_go_tail(uint8_t* b, int room);
/* An LT_CTRL of type 0x20-0x2F (stamp: when its check byte was read). */
void lab_ctrl(uint8_t type, const uint8_t* body, int n);
/* B6 / B7 heads. */
void lab_stamped_rx(uint8_t sync, const uint8_t* h, int n);
/* The transmit queue is empty and THRE is set: a stamped packet may be built now. */
void lab_tx_ready(void);
/* LINE, stamped: one more B5 is due (false: too many wait already). */
bool lab_b5_due(void);
/* An unstamped echo's round trip in whole fields (LINE). */
void lab_echo_fields(int rtt);
void lab_poll(void);
/* Rows for the screen in lab mode (r: first row; returns rows used). */
int  lab_draw(int r);
/* END ran: the summary takes the whole screen (lab_draw from row 0). */
int  lab_final(void);
/* Pad presses in lab mode: B aborts the step; true when taken (nothing else acts on them). */
bool lab_input(uint16_t in);
/* The call ended (DCD low) or a new call reached the stream. */
void lab_call_lost(void);
void lab_call_up(void);
/* dial(): after ATZ, before the dial (AT commands of a DIAL step); 0 when none. */
extern void (*lab_dial_hook)(void);
/* Each polled field edge (tick_quiet): an edge the interrupt counted with no poll since is a missed field, listed. */
void lab_field_polled(void);

#endif
