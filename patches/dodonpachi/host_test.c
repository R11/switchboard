/* host_test.c -- the hook's pure logic (ddp_logic.h) and lsnet.h on the host, driven by test_ddp.py: one command per
 * line on stdin, one answer line per command on stdout.
 *   seats                 START's seed for the two-seat room, then ls_arm()
 *   wire ID DATA          the wire pad of an SGL record (ddp_wire_of_record)
 *   fill P1 P2            the session's two records for this step's pads (seat order; wire or helper markers):
 *                         "id data push pull" per record, the held pads carried from the last fill
 *   step ID DATA          a step's up packet for that record at the current run (the bytes sent), then the next run
 *   rx HEX                those bytes in the FIFO, then ls_rx()
 *   take                  every run whose bundle is in: "run" then both records as fill prints them
 *   check R F SUM         the desync check's word (ddp_check) */
#include <stdio.h>
#include <string.h>

#define LS_HOST
#define LS_SEATS 2
#define LS_PADW  2
static unsigned char fifo[8192], tx[256];
static int fifo_head, fifo_tail, ntx;

static unsigned char ls_rd(int r)
{
    if (r == 20)
        return 0x60 | (fifo_head != fifo_tail);
    if (r == 24)
        return 0x80;
    return fifo_head != fifo_tail ? fifo[fifo_tail++] : 0;
}

static void ls_wr(unsigned char v)
{
    if (ntx < (int)sizeof tx)
        tx[ntx++] = v;
}

static void ls_sysres(void);
#include "lsnet.h"
#include "ddp_logic.h"

static void ls_sysres(void)
{
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

static struct ddp_per rec[2];
static ddp_u16 held[2];

static void fill(ddp_u16 a, ddp_u16 b)
{
    int i;

    held[0] = ddp_fill(&rec[0], ddp_seat_pad(a), held[0]);
    held[1] = ddp_fill(&rec[1], ddp_seat_pad(b), held[1]);
    for (i = 0; i < 2; i++)
        printf("%02x %04x %04x %04x%s", rec[i].id, rec[i].data, rec[i].push, rec[i].pull, i ? "" : " ");
}

int main(void)
{
    char line[20000], *h;
    unsigned id, d, a, b, r, f, sum, w;

    while (fgets(line, sizeof line, stdin)) {
        if (!strncmp(line, "seats", 5)) {
            ls_take_seed(0x4C530202UL);
            ls_arm();
            printf("%d\n", S.seats);
        } else if (sscanf(line, "wire %x %x", &id, &d) == 2) {
            printf("%04x\n", ddp_wire_of_record((unsigned char)id, (ddp_u16)d));
        } else if (sscanf(line, "fill %x %x", &a, &b) == 2) {
            fill((ddp_u16)a, (ddp_u16)b);
            printf("\n");
        } else if (sscanf(line, "step %x %x", &id, &d) == 2) {
            S.local = ddp_wire_of_record((unsigned char)id, (ddp_u16)d);
            ntx = 0;
            ls_offer();
            for (w = 0; w < (unsigned)ntx; w++)
                printf("%02x", tx[w]);
            printf("\n");
            S.run++;
        } else if (!strncmp(line, "rx ", 3)) {
            for (h = line + 3; h[0] && h[1] && h[0] != '\n'; h += 2) {
                sscanf(h, "%2x", &b);
                fifo[fifo_head++] = (unsigned char)b;
            }
            ls_rx();
            printf("ok\n");
        } else if (!strncmp(line, "take", 4)) {
            while (ls_have()) {
                printf("%lu ", S.run);
                fill(ls_pad_of(0), ls_pad_of(1));
                printf(";");
                S.run++;
            }
            printf("\n");
        } else if (sscanf(line, "check %x %x %x", &r, &f, &sum) == 3) {
            printf("%08lx\n", ddp_check((unsigned char)r, (ddp_u16)f, sum));
        } else {
            printf("?\n");
        }
        fflush(stdout);
    }
    return 0;
}
