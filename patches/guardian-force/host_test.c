/* host_test.c -- the hook's pure logic (gf_logic.h), lsnet.h and lssave.h on the host, driven by test_gf.py: one
 * command per line on stdin, one answer line per command on stdout.
 *   seats                 START's seed for the two-seat room, then ls_arm()
 *   rec ID DATA           the wire pad of an SBL record (gf_wire_of_record)
 *   game W                the kernel's pad word for a wire pad (gf_game_pad)
 *   latch D U L           the frame function's latch of one player (gf_latch)
 *   step ID DATA          a step's up packet for that record at the current run (the bytes sent), then the next run
 *   rx HEX                those bytes in the FIFO, then ls_rx()
 *   take                  every run whose bundle is in: "run p1 p2", the kernel's pad words as hook_step writes them
 *   recs                  a session's records: size, then each record's id and data
 *   cfg                   a session's BUP config, its six words
 *   check I F S           the desync check's word (gf_check)
 *   stage LEN OWN         a staged save: header (GUARDF_ON, LEN data bytes, own OWN), data k*7+1
 *   read                  ls_bup Read into a buffer: "= ret sum"
 *   write SIZE            ls_bup Write of SIZE bytes 0x5A: "= ret len data-sum" (R lines for the real call)
 *   stat DEV              ls_bup Stat of a device: "= ret blocks" */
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
#include "gf_logic.h"

static void ls_sysres(void)
{
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

static unsigned long header[(8 + 36 + 0x1D0 + 3) / 4];

static long real(long op, long a)
{
    printf("R %ld %ld;", op, a);
    return 0x77;
}

#define LS_SAVE_AT   ((unsigned long)header)
#define LS_SAVE_MAX  0x1D0
#define LS_SAVE_ON() (LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) real(op, a)
#define LS_BE32(p)   ((unsigned long)(p)[0] << 24 | (unsigned long)(p)[1] << 16 | (p)[2] << 8 | (p)[3])
#include "lssave.h"

static void bupdir(unsigned char *d, unsigned long size)
{
    memset(d, 0, 36);
    memcpy(d, "GUARDF_ON", 9);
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
    static unsigned char out[0x400], in[0x400], dir[36];
    static struct gf_per recs[GF_RECS];
    static unsigned long tb[8];
    gf_u16 cfg[6];
    char line[20000], *h;
    unsigned id, d, u, l, w, b, len, own, size, dev;
    unsigned long f, s;
    long r;
    int k;

    while (fgets(line, sizeof line, stdin)) {
        if (!strncmp(line, "seats", 5)) {
            ls_take_seed(0x4C530202UL);
            ls_arm();
            printf("%d\n", S.seats);
        } else if (sscanf(line, "rec %x %x", &id, &d) == 2) {
            printf("%04x\n", gf_wire_of_record((unsigned char)id, (gf_u16)d));
        } else if (sscanf(line, "game %x", &w) == 1) {
            printf("%04x\n", gf_game_pad((gf_u16)w));
        } else if (sscanf(line, "latch %x %x %x", &d, &u, &l) == 3) {
            printf("%04x\n", gf_latch((gf_u16)d, (gf_u16)u, (gf_u16)l));
        } else if (sscanf(line, "step %x %x", &id, &d) == 2) {
            S.local = gf_wire_of_record((unsigned char)id, (gf_u16)d);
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
                printf("%lu %04x %04x;", S.run, gf_game_pad(gf_seat_pad(ls_pad_of(0))),
                       gf_game_pad(gf_seat_pad(ls_pad_of(1))));
                S.run++;
            }
            printf("\n");
        } else if (!strncmp(line, "recs", 4)) {
            memset(recs, 0xEE, sizeof recs);
            gf_recs_init(recs);
            printf("%u", (unsigned)sizeof recs[0]);
            for (k = 0; k < GF_RECS; k++)
                printf(" %02x:%04x", recs[k].id, recs[k].data);
            printf("\n");
        } else if (!strncmp(line, "cfg", 3)) {
            memset(cfg, 0xEE, sizeof cfg);
            gf_bup_config(cfg);
            for (k = 0; k < 6; k++)
                printf("%04x%s", cfg[k], k < 5 ? " " : "\n");
        } else if (sscanf(line, "check %x %lx %lx", &id, &f, &s) == 3) {
            printf("%08lx\n", gf_check((gf_u16)id, f, s));
        } else if (sscanf(line, "stage %u %u", &len, &own) == 2) {
            LS_SAVE->magic = LS_SAVE_MAGIC;
            LS_SAVE->len = (unsigned short)len;
            LS_SAVE->own = (unsigned short)own;
            bupdir(LS_SAVE->dir, len);
            for (k = 0; k < LS_SAVE_MAX; k++)
                LS_SAVE->data[k] = (unsigned char)(k * 7 + 1);
            printf("ok\n");
        } else if (!strncmp(line, "read", 4)) {
            bupdir(dir, 0);
            memset(out, 0, sizeof out);
            r = ls_bup(0, (long)dir, (long)out, 0, LS_B_READ);
            printf("= %ld %08lx\n", r, sum(out, LS_SAVE->len));
        } else if (sscanf(line, "write %u", &size) == 1) {
            bupdir(dir, size);
            memset(in, 0x5A, sizeof in);
            r = ls_bup(0, (long)dir, (long)in, 0, LS_B_WRITE);
            printf("= %ld %u %08lx\n", r, LS_SAVE->len, sum(LS_SAVE->data, LS_SAVE->len));
        } else if (sscanf(line, "stat %u", &dev) == 1) {
            memset(tb, 0, sizeof tb);
            r = ls_bup((long)dev, 0x1D0, (long)tb, 0, LS_B_STAT);
            printf("= %ld %lu\n", r, tb[4]);
        } else {
            printf("?\n");
        }
        fflush(stdout);
    }
    return 0;
}
