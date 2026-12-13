/* host_test.c -- the hook's pure logic (bgg_logic.h), lsnet.h and lssave.h with the data kept apart, on the host,
 * driven by test_bgg.py: one command per line on stdin, one answer line per command on stdout.
 *   seats                 START's seed for the two-seat room, then ls_arm()
 *   rec ID HI LO          the wire pad of an SGL record (bgg_wire_of_record)
 *   game W                the game's layout of a wire pad (bgg_game_pad)
 *   step ID HI LO         a step's up packet for that record at the current run (the bytes sent), then the next run
 *   rx HEX                those bytes in the FIFO, then ls_rx()
 *   take                  every run whose bundle is in: "run p1 p2" in the game's layout, as hook_rec answers them
 *   check W P S           the desync check's word (bgg_check)
 *   pool SEED N           the pool filled from SEED and stirred N times: its 256 bytes in hex
 *   stage LEN OWN         a staged save: header (GAREGGA_ON, LEN data bytes, own OWN), data k*7+1, data kept apart
 *   read                  ls_bup Read into a buffer, then the data let go (hook_bup): "= ret sum"
 *   write SIZE            ls_bup Write of SIZE bytes 0x5A: "= ret len data-sum" (R lines for the real call) */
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
#include "bgg_logic.h"

static void ls_sysres(void)
{
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

static unsigned long header[(8 + 36 + 0x14D0 + 3) / 4];   /* only the first 44 bytes are used */
static unsigned char data[0x14D0];
static volatile unsigned char *save_data;

static long real(long op, long a)
{
    printf("R %ld %ld;", op, a);
    return 0x77;
}

#define LS_SAVE_AT   ((unsigned long)header)
#define LS_SAVE_MAX  0x14D0
#define LS_SAVE_ON() (LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) real(op, a)
#define LS_BE32(p)   ((unsigned long)(p)[0] << 24 | (unsigned long)(p)[1] << 16 | (p)[2] << 8 | (p)[3])
#define LS_SAVE_DATA       (save_data)
#define LS_SAVE_HAS_DATA() (save_data != 0)
#include "lssave.h"

static void bupdir(unsigned char *d, unsigned long size)
{
    memset(d, 0, 36);
    memcpy(d, "GAREGGA_ON", 10);
    d[28] = size >> 24, d[29] = size >> 16, d[30] = size >> 8, d[31] = size;
}

static unsigned long sum(const unsigned char *p, int n)
{
    unsigned long s = 0;

    while (n-- > 0)
        s = s * 31 + *p++;
    return s & 0xFFFFFFFFUL;
}

int main(void)
{
    static unsigned char out[0x1600], in[0x1600], dir[36];
    static unsigned char pool[256];
    char line[20000], *h;
    unsigned id, hi, lo, w, b, len, own, size;
    unsigned long p, s, seed, n, x;
    long r;
    int k;

    while (fgets(line, sizeof line, stdin)) {
        if (!strncmp(line, "seats", 5)) {
            ls_take_seed(0x4C530202UL);
            ls_arm();
            printf("%d\n", S.seats);
        } else if (sscanf(line, "rec %x %x %x", &id, &hi, &lo) == 3) {
            printf("%04x\n", bgg_wire_of_record((unsigned char)id, (unsigned char)hi, (unsigned char)lo));
        } else if (sscanf(line, "game %x", &w) == 1) {
            printf("%04x\n", bgg_game_pad((bgg_u16)w));
        } else if (sscanf(line, "step %x %x %x", &id, &hi, &lo) == 3) {
            S.local = bgg_wire_of_record((unsigned char)id, (unsigned char)hi, (unsigned char)lo);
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
                printf("%lu %04x %04x;", S.run, bgg_game_pad(bgg_seat_pad(ls_pad_of(0))),
                       bgg_game_pad(bgg_seat_pad(ls_pad_of(1))));
                S.run++;
            }
            printf("\n");
        } else if (sscanf(line, "check %lx %lx %lx", &n, &p, &s) == 3) {
            printf("%08lx\n", bgg_check(n, p, s));
        } else if (sscanf(line, "pool %lx %lu", &seed, &n) == 2) {
            memset(pool, 0xEE, sizeof pool);
            x = bgg_pool_fill(pool, seed);
            while (n--)
                x = bgg_pool_stir(pool, x);
            for (k = 0; k < 256; k++)
                printf("%02x", pool[k]);
            printf("\n");
        } else if (sscanf(line, "stage %u %u", &len, &own) == 2) {
            LS_SAVE->magic = LS_SAVE_MAGIC;
            LS_SAVE->len = (unsigned short)len;
            LS_SAVE->own = (unsigned short)own;
            bupdir(LS_SAVE->dir, len);
            for (k = 0; k < (int)sizeof data; k++)
                data[k] = (unsigned char)(k * 7 + 1);
            save_data = data;
            printf("ok\n");
        } else if (!strncmp(line, "read", 4)) {
            bupdir(dir, 0);
            memset(out, 0, sizeof out);
            r = ls_bup(0, (long)dir, (long)out, 0, LS_B_READ);
            save_data = 0;
            printf("= %ld %08lx\n", r, sum(out, LS_SAVE->len));
        } else if (sscanf(line, "write %u", &size) == 1) {
            bupdir(dir, size);
            memset(in, 0x5A, sizeof in);
            r = ls_bup(0, (long)dir, (long)in, 0, LS_B_WRITE);
            printf("= %ld %u %08lx\n", r, LS_SAVE->len, sum(data, sizeof data));
        } else {
            printf("?\n");
        }
        fflush(stdout);
    }
    return 0;
}
