/* Host build of vf2save.h over patches/common/lssave.h for test_mkvf2.py. stdin, one command per line:
 *   stage N OWN LEN HEX | stage-bad    a staged block (N: session or not), then vf2_take
 *   write NAME HEX | read NAME probe|game | getdate | stat
 *                                      one vf2_bup call on device 0; prints "= ret" (a game read prints the bytes)
 *   drop | dump                        the title init's drop; prints "S len own name data(0/1) datahex8"
 * Every call passed to the console's own backup RAM prints "R op" and answers 0x77. */
#include <stdio.h>
#include <string.h>

static int on;
static unsigned long head[11], stage[(44 + 0x2CA8 + 3) / 4], data[0x2CA8 / 4 + 1], game[0x2CA8 / 4 + 1];

static long real(long op)
{
    printf("R %ld\n", op);
    return 0x77;
}

#define LS_SAVE_AT   ((unsigned long)head)
#define LS_SAVE_ON() (on)
#define LS_SAVE_REAL(op, a, b, c, d) ((void)(a), (void)(b), (void)(c), (void)(d), real(op))
#define LS_BE32(p)   ((unsigned long)(p)[0] << 24 | (unsigned long)(p)[1] << 16 | (p)[2] << 8 | (p)[3])
#define VF2_DATA_AT  ((unsigned long)data)
#define VF2_SAVE_BUF ((unsigned long)game)
#include "vf2save.h"

static void bupdir(unsigned char *d, const char *name, unsigned long size)
{
    memset(d, 0, 36);
    strncpy((char *)d, name, 11);
    d[28] = size >> 24, d[29] = size >> 16, d[30] = size >> 8, d[31] = size;
}

static int hex(const char *h, unsigned char *out)
{
    unsigned v;
    int n;

    for (n = 0; h[2 * n] && sscanf(h + 2 * n, "%2x", &v) == 1; n++)
        out[n] = (unsigned char)v;
    return n;
}

int main(void)
{
    char cmd[16], name[16], where[8], h[8192];
    static unsigned char buf[0x3000], dir[36];
    struct ls_save *st = (struct ls_save *)stage;
    unsigned long tb[6];
    int n, own, len, i;

    while (scanf("%15s", cmd) == 1) {
        if (!strcmp(cmd, "stage")) {
            (void)!scanf("%d %d %d %8191s", &on, &own, &len, h);
            memset(stage, 0, sizeof(stage));
            st->magic = LS_SAVE_MAGIC;
            st->own = (unsigned short)own;
            st->len = (unsigned short)len;
            bupdir(st->dir, VF2_SAVE_NAME, (unsigned long)len);
            hex(h, st->data);
            vf2_take(st, on);
            printf("T %d\n", st->magic == LS_SAVE_MAGIC);
        } else if (!strcmp(cmd, "stage-bad")) {
            memset(stage, 0, sizeof(stage));
            st->magic = LS_SAVE_MAGIC;
            st->len = 0x2CA9;
            on = 1;
            vf2_take(st, on);
        } else if (!strcmp(cmd, "write")) {
            (void)!scanf("%15s %8191s", name, h);
            n = hex(h, buf);
            bupdir(dir, name, (unsigned long)n);
            printf("= %ld\n", vf2_bup(0, (long)dir, (long)buf, 0, LS_B_WRITE));
        } else if (!strcmp(cmd, "read")) {
            (void)!scanf("%15s %7s", name, where);
            bupdir(dir, name, 0);
            memset(game, 0, 8);
            n = (int)vf2_bup(0, (long)dir, strcmp(where, "game") ? (long)data : (long)game, 0, LS_B_READ);
            printf("= %d", n);
            if (!strcmp(where, "game"))
                for (printf(" "), i = 0; i < 4; i++)
                    printf("%02x", ((unsigned char *)game)[i]);
            printf("\n");
        } else if (!strcmp(cmd, "getdate"))
            printf("= %ld\n", vf2_bup(0x12345678, (long)buf, 0, 0, VF2_B_GETDATE));
        else if (!strcmp(cmd, "stat"))
            printf("= %ld\n", vf2_bup(0, 0x2CA8, (long)tb, 0, LS_B_STAT));
        else if (!strcmp(cmd, "drop"))
            vf2_save_data = 0;
        else if (!strcmp(cmd, "dump")) {
            printf("S %u %u %.11s %d ", LS_SAVE->magic == LS_SAVE_MAGIC ? LS_SAVE->len : 9999, LS_SAVE->own,
                   (const char *)LS_SAVE->dir, vf2_save_data != 0);
            for (i = 0; i < 4; i++)
                printf("%02x", ((unsigned char *)data)[i]);
            printf("\n");
        }
        fflush(stdout);
    }
    return 0;
}
