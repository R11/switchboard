/* labint.h - lab mode's parts (lab.c, labsd.c, labprobe.c, labseat.c) to each other. */

#ifndef LABINT_H
#define LABINT_H

#include <stdint.h>

#include "labwire.h"

#define LAB_BODY_MAX  4192           /* a result's probe body, all parts */
#define LAB_SAMPLES   640          /* 1,280 B: also a control packet's scratch (at most 1,010 B) */
#define LAB_MAN_AT    96             /* IDENT reads the manifest into lab_body here, then moves it behind its head */
#define LAB_MAN_MAX   4096
#define LAB_BLOB_MAX  (32u * 1024u)

extern uint32_t lab_session;
extern uint8_t  lab_body[LAB_BODY_MAX] __attribute__((aligned(4)));
extern uint16_t lab_samp[LAB_SAMPLES];    /* also scratch between steps (a result's parts) */

/* Samples for a probe's min/median/.../max: kept exactly up to LAB_SAMPLES, then a fixed-seed reservoir. */
void lab_samp_reset(void);
void lab_sample(uint16_t v);
int  lab_samp_n(void);
uint32_t lab_samp_seen(void);
/* min, median, p90, p99, max of the samples kept; min and max over every sample seen. */
void lab_samp_stats(uint16_t out[5]);

/* While a step runs: the stream serviced (svc, pings), its pad and limits checked. 0, or the status that ends it. */
int  lab_service(void);
/* The same in a raw window: no stream, only the pad, the budget and the carrier. */
int  lab_raw_service(void);
/* A loaded blob, whole and matching crc: its bytes and length, else 0 with *missing the first offset not in. */
const uint8_t* lab_blob(uint8_t id, uint32_t crc, int* len, uint16_t* missing);
#ifdef LAB_HOST_TEST
void lab_host_work(uint32_t bytes);     /* the host test's clock: a blob's CRC takes the Saturn's time */
void lab_host_move(uint32_t bytes);     /* ... and a memmove of the record buffer */
#else
#define lab_host_work(bytes) ((void)0)
#define lab_host_move(bytes) ((void)0)
#endif
/* Where a probe's code is (lab_where) and its run (lab_run): a missed field is listed with them (step_finish). */
enum { LAB_AT_NONE, LAB_AT_LOOP, LAB_AT_STALL, LAB_AT_UART, LAB_AT_TAIL };
extern volatile uint8_t lab_where;
extern volatile uint32_t lab_run;
/* LAB_LOAD: a piece of blob id (total bytes) at off. */
void lab_blob_piece(uint8_t id, uint16_t total, uint16_t off, const uint8_t* p, int n);
extern uint16_t lab_probe_gap;       /* a raw probe's longest gap between UART reads (phi/128) */
extern uint32_t lab_probe_ovr;       /* and the overruns it saw */
/* Ends a step's timed phi/8 spans: the next stamp is a whole field after them. */
void lab_after_timed(void);

/* Probes: a check before the ACK (status; *flags LAB_ACK_RAW for a raw window; *arg for status 7), then the run,
 * which leaves its body in lab_body and returns (status, body length). */
int  lab_fifo_check(const uint8_t* p, int n, uint8_t* flags);
int  lab_fifo_run(const uint8_t* p, int* len);
int  lab_xor_check(const uint8_t* p, int n);
int  lab_xor_run(const uint8_t* p, int* len);
int  lab_decode_check(const uint8_t* p, int n, uint16_t* arg);
int  lab_decode_run(const uint8_t* p, int* len);
int  lab_seat_check(const uint8_t* p, int n, uint8_t* flags, uint16_t* arg);
int  lab_seat_run(const uint8_t* p, int* len);

/* The SD record (labsd.c). The RAM buffer takes records at any time; the card only inside a granted window. */
typedef struct {
    uint8_t  sat, aether, man_status, fw_len;
    char     fw[32];
    uint16_t man_len;
    uint32_t man_crc;
} lab_card_t;
static inline uint8_t* lab_man(void) { return lab_body + LAB_MAN_AT; }
extern lab_card_t lab_card;
void     labsd_new_session(void);
int      labsd_add(uint8_t type, const uint8_t* p, int n);
int      labsd_add2(uint8_t type, const uint8_t* a, int an, const uint8_t* b, int bn);
void     labsd_note(uint8_t what, uint32_t arg);
uint32_t labsd_pending(void);
int      labsd_due(void);           /* records wait that are more than the windows' own SDW notes */
uint32_t labsd_written(void);
const char* labsd_path(void);
int      labsd_enabled(void);
/* A granted window of ms: IDENT's card facts (ident), a LAB_GET read (get_len > 0), then pending records written.
 * Fills the LAB_SDDONE body after the session (19 - 4 bytes); returns its status. */
int      labsd_window(uint16_t ms, int ident, uint32_t get_off, uint16_t get_len, uint8_t* data, int* data_len,
                      uint8_t* done);
enum { LAB_NOTE_CALL_LOST = 1, LAB_NOTE_REDIAL, LAB_NOTE_SILENT, LAB_NOTE_BUTTON, LAB_NOTE_UNACKED, LAB_NOTE_DROPPED,
       LAB_NOTE_RESET_SEEN, LAB_NOTE_EXIT };

#endif
