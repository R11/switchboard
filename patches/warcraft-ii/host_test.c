/* The library's logic (run.h, chan.h over lsnet.h) on the host for test_wc2.py: two consoles in one process (lsnet's
 * S swapped per command), one command per line on stdin, one answer line on stdout. Hex is lower case. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LS_HOST
#define LS_SEATS 2
#define LS_PADW  12
static int cur;                         /* the console a command is for */
static int leave[2], resets[2];
static unsigned char fifo[2][1 << 16];
static unsigned fifo_head[2], fifo_tail[2];
static unsigned char tx[1 << 12];
static unsigned ntx;
#define LS_LEAVE_OF(pad) leave[cur]

static unsigned char ls_rd(int r)
{
    if (r == 20)
        return 0x60 | (fifo_head[cur] != fifo_tail[cur]);
    if (r == 24)
        return 0x80;
    return fifo_head[cur] != fifo_tail[cur] ? fifo[cur][fifo_tail[cur]++ & 0xFFFF] : 0;
}

static void ls_wr(unsigned char v)
{
    tx[ntx++ & 0xFFF] = v;
}

static void ls_sysres(void);

#include "../common/lsnet.h"
#include "run.h"

static void ls_sysres(void)
{
    resets[cur]++;
    S.st = LS_IDLE;
}

static __typeof__(S) SS[2];
static struct ch C[2];
static struct seat ST[2];

static void use(int c)
{
    memcpy(&SS[cur], &S, sizeof S);
    cur = c;
    memcpy(&S, &SS[cur], sizeof S);
}

static void hexout(const unsigned char *p, unsigned n)
{
    unsigned i;

    for (i = 0; i < n; i++)
        printf("%02x", p[i]);
}

/* The packets this command made, whole (the up queue drained as the VBL task would), then " .". */
static void sent(void)
{
    while (S.txh != S.txt)
        ls_tx();
    hexout(tx, ntx);
    ntx = 0;
    puts(" .");
}

static unsigned hexin(const char *p, unsigned char *out, unsigned max)
{
    unsigned n = 0, v;

    while (p[0] && p[1] && p[0] != '\n' && p[0] != ' ' && n < max && sscanf(p, "%2x", &v) == 1) {
        out[n++] = (unsigned char)v;
        p += 2;
    }
    return n;
}

static const char *arg(const char *line, int k)
{
    while (k--) {
        line = strchr(line, ' ');
        if (!line)
            return "";
        line++;
    }
    return line;
}

int main(void)
{
    char line[8192], cmd[32];
    unsigned c, a, b, n, i;
    unsigned char buf[4096], m[CH_W], s[CH_W];

    setvbuf(stdout, NULL, _IOLBF, 0);
    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "%31s %u", cmd, &c) < 1)
            continue;
        use(c & 1);
        if (!strcmp(cmd, "init")) {                     /* x_init up to the seat handshake */
            memset(&S, 0, sizeof S);
            ls_take_seed((unsigned long)LS_MAGIC << 16 | 2u << 8 | LS_PADW);
            ls_arm();
            ch_init(&C[cur]);
            memset(&ST[cur], 0, sizeof ST[cur]);
            leave[cur] = resets[cur] = 0;
            fifo_head[cur] = fifo_tail[cur] = 0;
            puts("ok");
        } else if (!strcmp(cmd, "rx")) {                /* the bytes arrive; ls_rx reads them */
            n = hexin(arg(line, 2), buf, sizeof buf);
            for (i = 0; i < n; i++)
                fifo[cur][fifo_head[cur]++ & 0xFFFF] = buf[i];
            while (fifo_head[cur] != fifo_tail[cur])
                ls_rx();
            ntx = 0;
            printf("ok %u\n", ls_have());
        } else if (!strcmp(cmd, "state")) {
            printf("run %lu rx_next %lu v2 %u v3 %u every %u rx_bad %u reset %d seen %u masks %u seat %u leave %d\n",
                   S.run, S.rx_next, S.v2, S.v3, S.every, S.aux[LS_RX_BAD], resets[cur], ST[cur].seen,
                   ST[cur].masks, run_seat(&ST[cur], 8), leave[cur]);
        } else if (!strcmp(cmd, "chan")) {
            const struct ch *h = &C[cur];
            printf("count %u next_tx %u sent_hi %u acked %u exp %u base %u nak %u lat %u rewinds %u gaps %u dups %u "
                   "full %u\n", h->count, h->next_tx, h->sent_hi, h->acked, h->exp, h->base, h->nak, h->lat,
                   h->rewinds, h->gaps, h->dups, h->full);
        } else if (!strcmp(cmd, "setrun")) {
            sscanf(line, "%*s %*u %u", &a);
            S.run = a;
            puts("ok");
        } else if (!strcmp(cmd, "have")) {
            printf("%u\n", ls_have());
        } else if (!strcmp(cmd, "begin")) {            /* begin c: run_begin */
            run_begin(&C[cur]);
            sent();
        } else if (!strcmp(cmd, "stall")) {            /* stall c first: ls_wait's first packet, or a repeat */
            sscanf(line, "%*s %*u %u", &a);
            if (a)
                S.aux[LS_STALLS]++;
            ls_send_up(LS_STALL);
            S.waited = 1;
            sent();
        } else if (!strcmp(cmd, "came")) {             /* ls_wait: the bundle came */
            if (S.v2)
                ls_send(S.up_pad, 0);
            sent();
        } else if (!strcmp(cmd, "flag")) {             /* flag c: leave_start (A+B+C+Start, or the other gone) */
            leave[cur] = 1;
            puts("ok");
        } else if (!strcmp(cmd, "leave")) {            /* leave c again: the close's leave() step */
            sscanf(line, "%*s %*u %u", &a);
            leave[cur] = 1;
            run_leave(a);
            sent();
        } else if (!strcmp(cmd, "end")) {              /* end c peer */
            sscanf(line, "%*s %*u %u", &a);
            run_end(&C[cur], &ST[cur], a);
            puts("ok");
        } else if (!strcmp(cmd, "idle")) {             /* idle c peer: after end */
            sscanf(line, "%*s %*u %u", &a);
            printf("%u\n", run_peer_idle(&ST[cur], a));
        } else if (!strcmp(cmd, "row")) {              /* row c run: the bundle's two slots */
            sscanf(line, "%*s %*u %u", &a);
            hexout(S.q[a % LS_QN][0].b, CH_W);
            putchar(' ');
            hexout(S.q[a % LS_QN][1].b, CH_W);
            putchar('\n');
        } else if (!strcmp(cmd, "put")) {
            hexin(arg(line, 2), buf, CH_W);
            ch_put(&C[cur], buf);
            printf("%u\n", ch_room(&C[cur]));
        } else if (!strcmp(cmd, "room")) {
            printf("%u\n", ch_room(&C[cur]));
        } else if (!strcmp(cmd, "ready")) {
            sscanf(line, "%*s %*u %u", &a);
            printf("%u\n", ch_ready(&C[cur], a));
        } else if (!strcmp(cmd, "pair")) {             /* pair c k master */
            sscanf(line, "%*s %*u %u %u", &a, &b);
            ch_pair(&C[cur], a, b, m, s);
            hexout(m, CH_W);
            putchar(' ');
            hexout(s, CH_W);
            putchar('\n');
        } else if (!strcmp(cmd, "slot")) {             /* slot c run: ch_tick + ch_slot alone */
            sscanf(line, "%*s %*u %u", &a);
            ch_tick(&C[cur], a);
            ch_slot(&C[cur], a, buf);
            hexout(buf, CH_W);
            putchar('\n');
        } else if (!strcmp(cmd, "peer")) {             /* peer c run slot */
            sscanf(line, "%*s %*u %u", &a);
            hexin(arg(line, 3), buf, CH_W);
            ch_peer(&C[cur], a, buf);
            puts("ok");
        } else {
            puts("?");
        }
    }
    return 0;
}
