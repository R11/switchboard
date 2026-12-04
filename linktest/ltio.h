/* ltio.h - what lab mode uses of the link test's main.c (its stream, counters, knobs and call). */

#ifndef LTIO_H
#define LTIO_H

#include <stdint.h>
#include <saturn_io/uart.h>

typedef struct {
    uint32_t up_b, down_b, up_p, down_p, gaps, resends, skipped, cts_low, oe, fe, bad, draw_ticks;
    uint16_t gap_max;               /* longest service gap since the last lt_counts(.., 1) */
} lt_counts_t;

int  lt_online(void);               /* on a call, in the stream */
const saturn_uart16550_t* lt_uart(void);
void lt_svc(void);
void lt_svc_rebase(void);           /* the service gap starts again now (after a timed phi/8 span) */
int  lt_tx_idle(void);              /* the queue is empty and the UART has sent it */
int  lt_queue(const uint8_t* p, int n);
uint32_t lt_txq_free(void);
uint32_t lt_rx_bytes(void);         /* every byte read from the stream so far */
/* main.c's printf: %s %c %d %u %x, widths, '-'. */
int  lt_fmt(char* out, int max, const char* f, ...);
void lt_ctl(uint8_t type, const uint8_t* body, int n);       /* body under 200 bytes */
/* head[0] the type, then a body of up to 1,000 bytes; pkt: room for n + 6 bytes, apart from head. */
void lt_ctl_head(const uint8_t* head, int n, uint8_t* pkt);
void lt_counts(lt_counts_t* c, int restart_gap);
uint16_t lt_presses(void);
void lt_say(int colour, const char* m);
void lt_draw(void);
void lt_parser_lab(int on);         /* and a packet in progress is dropped */
/* A stamped echo or peer packet, as on_echo / on_peer take the unstamped ones (credits, gaps, offsets). */
void lt_on_echo(uint8_t seq, uint16_t t);
void lt_on_peer(uint8_t idx, uint8_t seq, uint16_t t, uint8_t flags);

/* LINE: the knobs for a step (size in bytes, CFG's rate, dir, mode); a field of traffic; back to the old knobs. */
void lt_line_begin(uint16_t size, uint8_t rate, uint8_t dir, uint8_t mode);
int  lt_line_field(void);           /* 0, or LAB_CALL_LOST */
void lt_line_end(void);

/* DIAL: hang up (BYE first), then the knobs' dial; *atd fields from ATD to CONNECT, *fell_back the default dial
 * answered in its place. */
void lt_hang_up(void);
int  lt_redial(uint8_t ec, uint8_t comp, uint8_t mod, uint8_t rep, uint32_t* atd, uint8_t* fell_back);
const char* lt_connect_line(void);
int  lt_modem_open(void);
void lt_exit(void);

#endif
