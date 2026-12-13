/* host_test.c -- the hook's pure logic (bats_logic.h) and lsnet.h on the host, driven by test_bats.py: one command per
 * line on stdin, one answer line per command on stdout.
 *   seats                 START's seed for the two-seat room, then ls_arm()
 *   rec ID HI LO          the wire pad of an SGL record (bats_wire_of_record)
 *   game W                the game's layout of a wire pad (bats_game_pad)
 *   step ID HI LO         a step's up packet for that record at the current run (the bytes sent), then the next run
 *   rx HEX                those bytes in the FIFO, then ls_rx()
 *   take                  every run whose bundle is in: "run p1 p2" in the game's layout, as hook_rec answers them
 *   check F S SUM         the desync check's word (bats_check) */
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
#include "bats_logic.h"

static void ls_sysres(void)
{
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

int main(void)
{
    char line[20000], *h;
    unsigned id, hi, lo, w, f, s, sum, b;

    while (fgets(line, sizeof line, stdin)) {
        if (!strncmp(line, "seats", 5)) {
            ls_take_seed(0x4C530202UL);
            ls_arm();
            printf("%d\n", S.seats);
        } else if (sscanf(line, "rec %x %x %x", &id, &hi, &lo) == 3) {
            printf("%04x\n", bats_wire_of_record((unsigned char)id, (unsigned char)hi, (unsigned char)lo));
        } else if (sscanf(line, "game %x", &w) == 1) {
            printf("%04x\n", bats_game_pad((bats_u16)w));
        } else if (sscanf(line, "step %x %x %x", &id, &hi, &lo) == 3) {
            S.local = bats_wire_of_record((unsigned char)id, (unsigned char)hi, (unsigned char)lo);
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
                printf("%lu %04x %04x;", S.run, bats_game_pad(bats_seat_pad(ls_pad_of(0))),
                       bats_game_pad(bats_seat_pad(ls_pad_of(1))));
                S.run++;
            }
            printf("\n");
        } else if (sscanf(line, "check %x %x %x", &f, &s, &sum) == 3) {
            printf("%08lx\n", bats_check((bats_u16)f, (bats_u16)s, sum));
        } else {
            printf("?\n");
        }
        fflush(stdout);
    }
    return 0;
}
