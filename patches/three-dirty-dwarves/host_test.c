/* host_test.c -- the hook's pure logic (tdd3_logic.h over tdd_logic.h) and lsnet.h's sender on the host, driven by
 * test_tdd3.py: one command per line on stdin, one answer line per command on stdout. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "tdd3_logic.h"

#define LS_HOST
#define LS_SEATS 3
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

static struct tl_state T;
static unsigned t_local, t_acc, t_together;     /* as hook.c's parse and step keep them */

static void put_tx(void)
{
    int i;

    for (i = 0; i < ntx; i++)
        printf("%02x", tx[i]);
    putchar('\n');
    ntx = 0;
}

static void read_row(const char *line, unsigned *a, t3_u16 *row)
{
    unsigned v[8] = {0};
    int i;
    sscanf(line, "%*s %x %x %x %x %x", &v[0], &v[1], &v[2], &v[3], &v[4]);
    a[0] = v[0];
    for (i = 0; i < 4; i++)
        row[i] = (t3_u16)v[1 + i];
}

int main(void)
{
    char line[4096], cmd[32];
    unsigned a[8];
    unsigned i;

    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "%31s", cmd) != 1)
            continue;
        if (!strcmp(cmd, "seats")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", t3_seats(a[0]));
        } else if (!strcmp(cmd, "marks")) {
            printf("%04x %04x\n", T3_BARRIER, T3_ABSENT);
        } else if (!strcmp(cmd, "towire")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%04x\n", t3_to_wire(a[0]));
        } else if (!strcmp(cmd, "fromwire")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%04x\n", t3_from_wire(a[0]));
        } else if (!strcmp(cmd, "roundtrip")) {   /* every 13-bit game word there and back; distinct wire words */
            static unsigned char seen[65536];
            unsigned bad = 0, dup = 0, w;
            memset(seen, 0, sizeof seen);
            for (i = 0; i < 0x2000; i++) {
                w = t3_to_wire(i);
                bad += t3_from_wire(w) != i;
                dup += seen[w]++ != 0;
                bad += w == T3_BARRIER || w == T3_ABSENT;
            }
            printf("bad %u dup %u\n", bad, dup);
        } else if (!strcmp(cmd, "local")) {
            tl_u32 pres[2], btn[2];
            sscanf(line, "%*s %u %x %u %x", &a[0], &a[1], &a[2], &a[3]);
            pres[0] = a[0]; btn[0] = a[1]; pres[1] = a[2]; btn[1] = a[3];
            printf("%04x\n", t3_local(pres, btn));
        } else if (!strcmp(cmd, "present")) {
            t3_u16 row[4];
            sscanf(line, "%*s %u %u %x %x %x %x %x", &a[0], &a[1], &a[2], &a[3], &a[4], &a[5], &a[6]);
            for (i = 0; i < 4; i++)
                row[i] = (t3_u16)a[2 + i];
            printf("%x\n", t3_present(a[0], a[1], row, a[6]));
        } else if (!strcmp(cmd, "buttons")) {
            t3_u16 row[4];
            read_row(line, a, row);
            for (i = 0; i < 3; i++)
                printf("%04x%c", t3_buttons(row, a[0], i), i < 2 ? ' ' : '\n');
        } else if (!strcmp(cmd, "clk")) {      /* clk <ticks> <frc>[m] ...: polls (m: masked); total fields counted */
            struct t3_clk C;
            const char *p = strchr(line, ' ');
            unsigned ticks, frc, k = 0;
            int used;
            memset(&C, 0, sizeof C);
            sscanf(p, " %u%n", &ticks, &used);
            p += used;
            while (sscanf(p, " %x%n", &frc, &used) == 1) {
                p += used;
                if (*p == 'r') {            /* r: a load begins (the clock restarts) */
                    t3_clk_restart(&C);
                    p++;
                }
                k += t3_masked_fields(&C, frc, *p == 'm', ticks);
                if (*p == 'm')
                    p++;
            }
            printf("%u\n", k);
        } else if (!strcmp(cmd, "uppad")) {    /* uppad <acc> <local> <fields since the last step> <together> */
            sscanf(line, "%*s %x %x %u %u", &a[0], &a[1], &a[2], &a[3]);
            printf("%04x\n", t3_up_pad(a[0], a[1], a[2], a[3]));
        } else if (!strcmp(cmd, "treset")) {
            tl_reset(&T);
            puts("ok");
        } else if (!strcmp(cmd, "apply")) {     /* apply <present> <row x4>: the game's pad block after this step */
            t3_u16 row[4];
            unsigned chg;
            read_row(line, a, row);
            chg = t3_apply(&T, row, a[0]);
            printf("chg %u count %u any %u held %04x %04x %04x edge %04x %04x %04x src %02x %02x %02x\n", chg,
                   T.x.count, T.x.any, T.x.held[0], T.x.held[1], T.x.held[2], T.x.edge[0], T.x.edge[1], T.x.edge[2],
                   T.x.src[0], T.x.src[1], T.x.src[2]);
        } else if (!strcmp(cmd, "lsinit")) {    /* a session's start, as hook.c's session_start */
            memset(&S, 0, sizeof S);
            ls_take_seed(0x4C530302UL);
            ls_arm();
            t_acc = t_together = 0;
            ntx = 0;
            puts("ok");
        } else if (!strcmp(cmd, "rx")) {        /* rx <hex>: bytes from the helper, then ls_rx() */
            const char *p = strchr(line, ' ');
            for (p = p ? p + 1 : line; p[0] && p[1] && p[0] != '\n'; p += 2) {
                sscanf(p, "%2x", &a[0]);
                if (fifo_head < (int)sizeof fifo)
                    fifo[fifo_head++] = (unsigned char)a[0];
            }
            ls_rx();
            puts("ok");
        } else if (!strcmp(cmd, "parse")) {     /* parse <game pad>: one parse of this console's pad, as tdd_parse_c */
            sscanf(line, "%*s %x", &a[0]);
            t_local = a[0];
            t_acc |= a[0];
            if (t3_leave_parse(a[0]))
                t_together = 1;
            puts("ok");
        } else if (!strcmp(cmd, "step")) {      /* step <fields since the last step>: ls_step's send; the packets */
            sscanf(line, "%*s %u", &a[0]);
            S.local = t3_up_pad(t_acc, t_local, a[0], t_together);
            t_acc = t_together = 0;
            ls_poll();
            ls_offer();
            put_tx();
        } else if (!strcmp(cmd, "stall")) {     /* ls_wait's resend of this run's packet */
            ls_send_up(LS_STALL);
            put_tx();
        } else if (!strcmp(cmd, "next")) {      /* the run's bundle played */
            S.run++;
            puts("ok");
        } else if (!strcmp(cmd, "ka")) {        /* a field with nothing sent for a while: ls_keepalive */
            S.quiet = 200;
            ls_keepalive();
            put_tx();
        } else if (!strcmp(cmd, "bootzero")) {  /* bootzero <image end> <sp>: hook_boot's zero ranges */
            unsigned lo, hi, n;
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            for (i = n = 0; t3_zero_range(i, a[0], a[1], &lo, &hi); i++)
                if (lo < hi)
                    printf("%s%08X-%08X", n++ ? " " : "", lo, hi);
            printf("%s\n", n ? "" : "-");
        } else if (!strcmp(cmd, "recfix")) {    /* recfix <len> <rec bytes x4>: the online Read's record */
            unsigned char rec[4];
            sscanf(line, "%*s %u %x %x %x %x", &a[0], &a[1], &a[2], &a[3], &a[4]);
            for (i = 0; i < 4; i++)
                rec[i] = (unsigned char)a[1 + i];
            t3_rec_online(rec, a[0]);
            printf("%02x %02x %02x %02x\n", rec[0], rec[1], rec[2], rec[3]);
        } else if (!strcmp(cmd, "alloc")) {     /* alloc <MEM_Malloc's result> <size> <kind>: the guard's verdict */
            t3_u32 detail = 0, code;
            sscanf(line, "%*s %x %x %x", &a[0], &a[1], &a[2]);
            code = t3_alloc_fault(a[0], a[1], a[2], &detail);
            printf("%08x %08x\n", code, code ? detail : 0);
        } else {
            printf("? %s\n", cmd);
        }
        fflush(stdout);
    }
    return 0;
}
