/* Host build of lssave.h for test_lssave.py. stdin, one command per line:
 *   session N | own N         LS_SAVE_ON() / the block's own from now on
 *   save NAME HEX DATE        the block holds a save: magic, its length, BupDir (NAME, datasize, DATE hex), data
 *   none | gone               the block holds no file (len 0) | no block at all (magic 0)
 *   stat DEV SIZE | setdate | read DEV NAME | dir DEV NAME TB | delete DEV NAME | write DEV NAME HEX
 *                             one ls_bup call; prints "= ret" and what it filled ("tb ...", "data HEX", "dir HEX")
 *   dump                      prints "S len own dir-hex data-hex"
 * Every call ls_bup passes to the console's own backup RAM prints "R op dev" and answers 0x77. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int on;
static unsigned long block[(8 + 36 + 0x574 + 3) / 4 + 1];

static long real(long op, long a, long b, long c, long d)
{
    (void)b, (void)c, (void)d;
    printf("R %ld %ld\n", op, a);
    return 0x77;
}

#define LS_SAVE_AT   ((unsigned long)block)
#define LS_SAVE_MAX  0x574
#define LS_SAVE_ON() (on)
#define LS_SAVE_REAL(op, a, b, c, d) real(op, a, b, c, d)
#define LS_BE32(p)   ((unsigned long)(p)[0] << 24 | (unsigned long)(p)[1] << 16 | (p)[2] << 8 | (p)[3])
#include "../lssave.h"

static int unhex(const char *h, unsigned char *out)
{
    int n = 0;
    unsigned v;

    for (; h[0] && h[1] && sscanf(h, "%2x", &v) == 1; h += 2)
        out[n++] = (unsigned char)v;
    return n;
}

static void hex(const char *tag, const unsigned char *p, int n)
{
    printf("%s ", tag);
    while (n-- > 0)
        printf("%02x", *p++);
    printf("\n");
}

static void bupdir(unsigned char *d, const char *name, unsigned long size, unsigned long date)
{
    memset(d, 0, 36);
    strncpy((char *)d, name, 11);
    d[24] = date >> 24, d[25] = date >> 16, d[26] = date >> 8, d[27] = date;
    d[28] = size >> 24, d[29] = size >> 16, d[30] = size >> 8, d[31] = size;
}

int main(void)
{
    char cmd[16], name[16], h[8192];
    static unsigned char buf[8192], dir[36];
    unsigned long tb[6];
    long dev, x, r;
    int n;

    while (scanf("%15s", cmd) == 1) {
        if (!strcmp(cmd, "session"))
            (void)!scanf("%d", &on);
        else if (!strcmp(cmd, "own"))
            (void)!scanf("%ld", &x), LS_SAVE->own = (unsigned short)x;
        else if (!strcmp(cmd, "save")) {
            (void)!scanf("%15s %8191s %lx", name, h, &x);
            n = unhex(h, LS_SAVE->data);
            LS_SAVE->magic = LS_SAVE_MAGIC;
            LS_SAVE->len = (unsigned short)n;
            bupdir(LS_SAVE->dir, name, (unsigned long)n, (unsigned long)x);
        } else if (!strcmp(cmd, "none"))
            LS_SAVE->magic = LS_SAVE_MAGIC, LS_SAVE->len = 0;
        else if (!strcmp(cmd, "gone"))
            LS_SAVE->magic = 0;
        else if (!strcmp(cmd, "stat")) {
            (void)!scanf("%ld %ld", &dev, &x);
            memset(tb, 0xEE, sizeof(tb));
            r = ls_bup(dev, x, (long)tb, 0, LS_B_STAT);
            printf("= %ld\ntb %lu %lu %lu %lu %lu %lu\n", r, tb[0], tb[1], tb[2], tb[3], tb[4], tb[5]);
        } else if (!strcmp(cmd, "setdate"))
            printf("= %lx\n", (unsigned long)ls_bup((long)buf, 0, 0, 0, LS_B_SETDATE));
        else if (!strcmp(cmd, "read")) {
            (void)!scanf("%ld %15s", &dev, name);
            memset(buf, 0xEE, LS_SAVE_MAX);
            bupdir(dir, name, 0, 0);
            printf("= %ld\n", ls_bup(dev, (long)dir, (long)buf, 0, LS_B_READ));
            hex("data", buf, LS_SAVE->len);
        } else if (!strcmp(cmd, "dir")) {
            (void)!scanf("%ld %15s %ld", &dev, name, &x);
            memset(buf, 0xEE, 36);
            bupdir(dir, name, 0, 0);
            printf("= %ld\n", ls_bup(dev, (long)dir, x, (long)buf, LS_B_DIR));
            hex("dir", buf, 36);
        } else if (!strcmp(cmd, "delete")) {
            (void)!scanf("%ld %15s", &dev, name);
            bupdir(dir, name, 0, 0);
            printf("= %ld\n", ls_bup(dev, (long)dir, 0, 0, LS_B_DELETE));
        } else if (!strcmp(cmd, "write")) {
            (void)!scanf("%ld %15s %8191s", &dev, name, h);
            n = unhex(h, buf);
            bupdir(dir, name, (unsigned long)n, 0x01020304);
            printf("= %ld\n", ls_bup(dev, (long)dir, (long)buf, 0, LS_B_WRITE));
        } else if (!strcmp(cmd, "dump")) {
            printf("S %u %u ", LS_SAVE->len, LS_SAVE->own);
            hex("", LS_SAVE->dir, 36);
            hex("D", LS_SAVE->data, LS_SAVE->len);
        }
        fflush(stdout);
    }
    return 0;
}
