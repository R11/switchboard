/* host_test.c -- rsg_save.h (lssave.h with the data kept apart) on the host, driven by test_rsg.py: one command per
 * line on stdin, one answer line per command on stdout. Calls ls_bup passes to the console's own backup RAM print
 * "R op dev;" first and answer 0x77.
 *   stage LEN OWN SESSION [MAGIC]   the switchboard's block (SAV1 or MAGIC, LEN data bytes k*7+1, BupDir RADIANT_ON
 *                                   dated 12345678), then hook_boot's take: "keep N data D" (D: the data's offset in
 *                                   the block, or -1)
 *   retake SESSION                  hook_boot's take again on the same block (a warm reset): "keep N"
 *   stat DEV SIZE                   "= ret tb0..tb5"
 *   read DEV NAME                   hook_bup Read into a buffer of 0xEE: "= ret sum" over LS_SAVE_MAX bytes
 *   write DEV SIZE                  hook_bup Write of SIZE bytes 0x5A: "= ret len block-sum"
 *   verify DEV | setdate            "= ret"
 *   has                             "data 0|1" */
#include <stdio.h>
#include <string.h>

static int session;
static unsigned long header[11];

static long real(long op, long a)
{
    printf("R %ld %ld;", op, a);
    return 0x77;
}

#define LS_SAVE_AT   ((unsigned long)header)
#define LS_SAVE_ON() (session && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) real(op, a)
#define LS_BE32(p)   ((unsigned long)(p)[0] << 24 | (unsigned long)(p)[1] << 16 | (p)[2] << 8 | (p)[3])
#include "rsg_save.h"

static void bupdir(unsigned char *d, const char *name, unsigned long size, unsigned long date)
{
    memset(d, 0, 36);
    strncpy((char *)d, name, 11);
    d[24] = date >> 24, d[25] = date >> 16, d[26] = date >> 8, d[27] = date;
    d[28] = size >> 24, d[29] = size >> 16, d[30] = size >> 8, d[31] = size;
}

static unsigned long sum(const volatile unsigned char *p, int n)
{
    unsigned long s = 0;

    while (n-- > 0)
        s = (s * 31 + *p++) & 0xFFFFFFFFUL;
    return s;
}

int main(void)
{
    static unsigned long block[(SAVE_HEAD + LS_SAVE_MAX + 0x100) / 4];
    static unsigned char buf[0x1000], dir[36];
    struct ls_save *stage = (struct ls_save *)block;
    unsigned char *raw = (unsigned char *)block;
    char line[256], name[16];
    unsigned len, own, ses, size;
    unsigned long magic, tb[6], keep;
    long dev, r;
    int k, n;

    while (fgets(line, sizeof line, stdin)) {
        magic = LS_SAVE_MAGIC;
        if ((n = sscanf(line, "stage %u %u %u %lx", &len, &own, &ses, &magic)) >= 3) {
            memset(block, 0xCC, sizeof block);
            stage->magic = magic;
            stage->len = (unsigned short)len;
            stage->own = (unsigned short)own;
            bupdir(stage->dir, "RADIANT_ON", len, 0x12345678UL);
            for (k = 0; k < (int)len && SAVE_HEAD + k < (int)sizeof block; k++)
                raw[SAVE_HEAD + k] = (unsigned char)(k * 7 + 1);
            memset(header, 0xDD, sizeof header);
            session = (int)ses;
            keep = rsg_take(stage, session);
            printf("keep %lu data %ld\n", keep, rsg_save_data ? (long)(rsg_save_data - raw) : -1L);
        } else if (sscanf(line, "retake %u", &ses) == 1) {
            printf("keep %lu\n", rsg_take(stage, (int)ses));
        } else if (sscanf(line, "stat %ld %u", &dev, &size) == 2) {
            memset(tb, 0xEE, sizeof tb);
            r = hook_bup(dev, (long)size, (long)tb, 0, LS_B_STAT);
            printf("= %ld %lu %lu %lu %lu %lu %lu\n", r, tb[0], tb[1], tb[2], tb[3], tb[4], tb[5]);
        } else if (sscanf(line, "read %ld %15s", &dev, name) == 2) {
            bupdir(dir, name, 0, 0);
            memset(buf, 0xEE, sizeof buf);
            r = hook_bup(dev, (long)dir, (long)buf, 0, LS_B_READ);
            printf("= %ld %08lx\n", r, sum(buf, LS_SAVE_MAX));
        } else if (sscanf(line, "write %ld %u", &dev, &size) == 2) {
            bupdir(dir, "RADIANT_ON", size, 0x01020304UL);
            memset(buf, 0x5A, sizeof buf);
            r = hook_bup(dev, (long)dir, (long)buf, 0, LS_B_WRITE);
            printf("= %ld %u %08lx\n", r, LS_SAVE->len, sum(raw, (int)sizeof block));
        } else if (sscanf(line, "verify %ld", &dev) == 1) {
            bupdir(dir, "RADIANT_ON", 0, 0);
            printf("= %ld\n", hook_bup(dev, (long)dir, (long)buf, 0, 0));
        } else if (!strncmp(line, "setdate", 7)) {
            printf("= %lx\n", (unsigned long)hook_bup((long)buf, 0, 0, 0, LS_B_SETDATE));
        } else if (!strncmp(line, "has", 3)) {
            printf("data %d\n", rsg_save_data != 0);
        } else {
            printf("?\n");
        }
        fflush(stdout);
    }
    return 0;
}
