/* Host build of fvsave.h over patches/common/lssave.h for test_mkfv.py. stdin, one command per line:
 *   session N | own N | none     as patches/common/tests/lssave_host.c
 *   write NAME HEX | read NAME | getdate | stat
 *                                one fv_bup call on device 0; prints "= ret"
 *   dump                         prints "S len own name"
 * Every call passed to the console's own backup RAM prints "R op" and answers 0x77. */
#include <stdio.h>
#include <string.h>

static int on;
static unsigned long block[(8 + 36 + 0xC10 + 3) / 4 + 1];

static long real(long op)
{
    printf("R %ld\n", op);
    return 0x77;
}

#define LS_SAVE_AT   ((unsigned long)block)
#define LS_SAVE_MAX  0xC10
#define LS_SAVE_ON() (on)
#define LS_SAVE_REAL(op, a, b, c, d) ((void)(a), (void)(b), (void)(c), (void)(d), real(op))
#define LS_BE32(p)   ((unsigned long)(p)[0] << 24 | (unsigned long)(p)[1] << 16 | (p)[2] << 8 | (p)[3])
#include "../common/lssave.h"
#include "fvsave.h"

static void bupdir(unsigned char *d, const char *name, unsigned long size)
{
    memset(d, 0, 36);
    strncpy((char *)d, name, 11);
    d[28] = size >> 24, d[29] = size >> 16, d[30] = size >> 8, d[31] = size;
}

int main(void)
{
    char cmd[16], name[16], h[8192];
    static unsigned char buf[0x1000], dir[36];
    unsigned long tb[6];
    unsigned v;
    long x;
    int n;

    while (scanf("%15s", cmd) == 1) {
        if (!strcmp(cmd, "session"))
            (void)!scanf("%d", &on);
        else if (!strcmp(cmd, "own"))
            (void)!scanf("%ld", &x), LS_SAVE->own = (unsigned short)x;
        else if (!strcmp(cmd, "none"))
            LS_SAVE->magic = LS_SAVE_MAGIC, LS_SAVE->len = 0;
        else if (!strcmp(cmd, "write")) {
            (void)!scanf("%15s %8191s", name, h);
            for (n = 0; h[2 * n] && sscanf(h + 2 * n, "%2x", &v) == 1; n++)
                buf[n] = (unsigned char)v;
            bupdir(dir, name, (unsigned long)n);
            printf("= %ld\n", fv_bup(0, (long)dir, (long)buf, 0, LS_B_WRITE));
        } else if (!strcmp(cmd, "read")) {
            (void)!scanf("%15s", name);
            bupdir(dir, name, 0);
            printf("= %ld\n", fv_bup(0, (long)dir, (long)buf, 0, LS_B_READ));
        } else if (!strcmp(cmd, "getdate"))
            printf("= %ld\n", fv_bup(0x12345678, (long)buf, 0, 0, FV_B_GETDATE));
        else if (!strcmp(cmd, "stat"))
            printf("= %ld\n", fv_bup(0, 0xC10, (long)tb, 0, LS_B_STAT));
        else if (!strcmp(cmd, "dump"))
            printf("S %u %u %.11s\n", LS_SAVE->len, LS_SAVE->own, (const char *)LS_SAVE->dir);
        fflush(stdout);
    }
    return 0;
}
