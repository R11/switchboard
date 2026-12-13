/* host_test.c -- the hook's pure logic (fps_logic.h) and lsnet.h's sender and parser on the host, driven by
 * test_fps.py: one command per line on stdin, one answer line per command on stdout. */
#include <stdio.h>
#include <string.h>
#include "fps_logic.h"

#define LS_HOST
#define LS_SEATS 6
#define LS_PADW  2
#define LS_KEEPALIVE
static unsigned char fifo[4096], tx[64];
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

static void ls_sysres(void)
{
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

static fps_u8 ports[4], recs[FPS_NREC * FPS_REC];
static fps_u16 absent;

static void put_tx(void)
{
    int i;

    for (i = 0; i < ntx; i++)
        printf("%02x", tx[i]);
    putchar('\n');
    ntx = 0;
}

static void put_fake(void)
{
    int i;

    for (i = 0; i < 4; i++)
        printf("%02x", ports[i]);
    putchar(' ');
    for (i = 0; i < FPS_SEATS * FPS_REC; i++)
        printf("%02x", recs[i]);
    putchar('\n');
}

/* Hex bytes after the command's word and the first space-separated field. */
static int hex_bytes(const char *p, fps_u8 *out, int max)
{
    unsigned v;
    int n = 0;

    while (*p == ' ')
        p++;
    while (p[0] && p[1] && p[0] != '\n' && n < max) {
        if (p[0] == ' ') {
            p++;
            continue;
        }
        sscanf(p, "%2x", &v);
        out[n++] = (fps_u8)v;
        p += 2;
    }
    return n;
}

int main(void)
{
    char line[8192], cmd[32];
    unsigned a[8];
    fps_u16 row[FPS_SEATS];
    int i;

    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "%31s", cmd) != 1)
            continue;
        if (!strcmp(cmd, "seats")) {
            unsigned long d;
            sscanf(line, "%*s %lx", &d);
            printf("%d\n", ls_seed_seats(d));
        } else if (!strcmp(cmd, "local")) {     /* local <ports hex> <records hex> */
            fps_u8 b[4 + 16 * FPS_REC];
            memset(b, 0, sizeof b);
            hex_bytes(strchr(line, ' '), b, (int)sizeof b);
            printf("%04x\n", fps_local(b, b + 4));
        } else if (!strcmp(cmd, "fill")) {      /* fill <seats> <run> <six pads> */
            sscanf(line, "%*s %u %u %x %x %x %x %x %x", &a[0], &a[1], &a[2], &a[3], &a[4], &a[5], &a[6], &a[7]);
            for (i = 0; i < FPS_SEATS; i++)
                row[i] = (fps_u16)a[2 + i];
            if (a[1] == 0)
                absent = 0;
            absent = fps_absent(absent, a[1], (int)a[0], row);
            fps_fill(ports, recs, absent, row);
            put_fake();
        } else if (!strcmp(cmd, "seed")) {
            fps_u32 s, f, r, x;
            sscanf(line, "%*s %lx", &s);
            fps_seed(s, &f, &r, &x);
            printf("%08lx %08lx %08lx\n", f, r, x);
        } else if (!strcmp(cmd, "lsinit")) {    /* a session's start, as hook.c's arm */
            sscanf(line, "%*s %u", &a[0]);
            memset(&S, 0, sizeof S);
            ls_take_seed(0x4C530002UL | (unsigned long)a[0] << 8);
            ls_arm();
            absent = 0;
            ntx = 0;
            puts("ok");
        } else if (!strcmp(cmd, "rx")) {        /* rx <hex>: bytes from the helper, then ls_rx() */
            fps_u8 b[512];
            int n = hex_bytes(strchr(line, ' '), b, (int)sizeof b);
            for (i = 0; i < n && fifo_head < (int)sizeof fifo; i++)
                fifo[fifo_head++] = b[i];
            ls_rx();
            puts("ok");
        } else if (!strcmp(cmd, "play")) {      /* this run's bundle into the per-get's answer, as hook_getper */
            if (!ls_have()) {
                puts("no bundle");
                continue;
            }
            for (i = 0; i < FPS_SEATS; i++)
                row[i] = ls_pad_of(i);
            absent = fps_absent(absent, S.run, S.seats, row);
            fps_fill(ports, recs, absent, row);
            put_fake();
        } else if (!strcmp(cmd, "step")) {      /* step <local pad>: this run's packet */
            sscanf(line, "%*s %x", &a[0]);
            S.local = (ls_pad)a[0];
            ls_poll();
            ls_offer();
            put_tx();
        } else if (!strcmp(cmd, "next")) {
            S.run++;
            puts("ok");
        } else {
            printf("? %s\n", cmd);
        }
        fflush(stdout);
    }
    return 0;
}
