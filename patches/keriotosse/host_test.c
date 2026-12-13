/* host_test.c: ker4_logic.h over a host build of lsnet.h as hook.c configures it (4 seats, 2-byte pads), driven by
 * test_k4p.py, one command per line on stdin and one answer line per command on stdout. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "ker4_logic.h"

#define LS_HOST
#define LS_SEATS K4_NP
#define LS_PADW  2
#define LS_KEEPALIVE
#define LS_DROP_RESETS
#define LS_READ2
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

static int resets;
static void ls_sysres(void);

#include "lsnet.h"

static void ls_sysres(void)
{
    resets++;
    S.st = LS_IDLE;
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

static k4_u8 leave;

int main(void)
{
    char line[4096], cmd[32];
    unsigned a[8];
    unsigned i, n;

    S.up_run = ~0UL;
    S.lo = LS_NONE;
    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "%31s", cmd) != 1)
            continue;
        if (!strcmp(cmd, "init")) {             /* init <seats>: a new session */
            sscanf(line, "%*s %u", &a[0]);
            memset(&S, 0, sizeof S);
            leave = 0;
            printf("%d\n", ls_take_seed((unsigned long)LS_MAGIC << 16 | a[0] << 8 | LS_PADW));
            ls_arm();
        } else if (!strcmp(cmd, "rx")) {        /* rx <hex>: the helper's bytes, read as the VBL does */
            const char *p = strchr(line, ' ');
            for (p = p ? p + 1 : line; p[0] && p[1] && p[0] != '\n'; p += 2) {
                sscanf(p, "%2x", &a[0]);
                fifo[fifo_head++] = (unsigned char)a[0];
            }
            while (fifo_tail != fifo_head)
                ls_rx();
            fifo_head = fifo_tail = 0;
            puts("ok");
        } else if (!strcmp(cmd, "seats")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", k4_seats(a[0]));
        } else if (!strcmp(cmd, "local")) {
            k4_u8 ids[30];
            k4_u16 data[30];
            const char *p = line + 6;
            int used;
            for (n = 0; n < 30 && sscanf(p, "%x %x%n", &a[0], &a[1], &used) == 2; n++, p += used) {
                ids[n] = (k4_u8)a[0];
                data[n] = (k4_u16)a[1];
            }
            printf("%04x\n", k4_local(ids, data, n));
        } else if (!strcmp(cmd, "present")) {
            k4_u16 row[4];
            sscanf(line, "%*s %u %u %x %x %x %x %x", &a[0], &a[1], &a[2], &a[3], &a[4], &a[5], &a[6]);
            for (i = 0; i < 4; i++)
                row[i] = (k4_u16)a[2 + i];
            printf("%x\n", k4_present(a[0], a[1], row, a[6]));
        } else if (!strcmp(cmd, "buttons")) {
            k4_u16 row[4];
            sscanf(line, "%*s %x %x %x %x %x", &a[0], &a[1], &a[2], &a[3], &a[4]);
            for (i = 0; i < 4; i++)
                row[i] = (k4_u16)a[1 + i];
            for (i = 0; i < 4; i++)
                printf("%04x%c", k4_buttons(row, a[0], i), i < 3 ? ' ' : '\n');
        } else if (!strcmp(cmd, "field")) {     /* field <acc> <pad>: the new acc, and leave */
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            n = k4_field(&leave, a[0], a[1]);
            printf("%04x %u\n", n, leave);
        } else if (!strcmp(cmd, "step")) {      /* step <acc> <pad>: the step's pad, and leave */
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            n = k4_step_pad(&leave, a[0], a[1]);
            printf("%04x %u\n", n, leave);
        } else if (!strcmp(cmd, "send")) {      /* send <acc> <pad>: hook.c's step up to ls_offer; the bytes sent */
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            ntx = 0;
            S.local = (ls_pad)k4_step_pad(&leave, a[0], a[1]);
            ls_poll();
            ls_offer();
            for (i = 0; i < (unsigned)ntx; i++)
                printf("%02x", tx[i]);
            printf("%s\n", ntx ? "" : "-");
            if (ls_have())
                S.run++;
        } else if (!strcmp(cmd, "keepalive")) { /* keepalive <fields>: the VBL's, that many fields; the bytes sent */
            sscanf(line, "%*s %u", &a[0]);
            ntx = 0;
            for (i = 0; i < a[0]; i++)
                ls_keepalive();
            for (i = 0; i < (unsigned)ntx; i++)
                printf("%02x", tx[i]);
            printf("%s\n", ntx ? "" : "-");
        } else if (!strcmp(cmd, "savesum") || !strcmp(cmd, "saveok")) {
            /* savesum <92 bytes hex>: the checksum; saveok <magic> <len> <92 bytes hex>: 1 if the session takes it */
            k4_u8 rec[K4_SAVE_LEN];
            const char *p = strchr(line, ' ');
            int sum = !strcmp(cmd, "savesum");
            if (!sum)
                sscanf(line, "%*s %x %u", &a[0], &a[1]);
            p = sum ? p + 1 : strchr(strchr(p + 1, ' ') + 1, ' ') + 1;
            for (i = 0; i < K4_SAVE_LEN; i++, p += 2) {
                sscanf(p, "%2x", &a[2]);
                rec[i] = (k4_u8)a[2];
            }
            if (sum)
                printf("%02x\n", k4_save_sum(rec));
            else
                printf("%u\n", k4_save_ok(a[0], a[1], rec));
        } else if (!strcmp(cmd, "bootzero")) {  /* bootzero <image end> <sp>: hook_boot's zero ranges */
            unsigned lo, hi;
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            for (i = n = 0; k4_zero_range(i, a[0], a[1], &lo, &hi); i++)
                if (lo < hi)
                    printf("%s%08X-%08X", n++ ? " " : "", lo, hi);
            printf("%s\n", n ? "" : "-");
        } else {
            printf("? %s\n", cmd);
        }
        fflush(stdout);
    }
    return 0;
}
