/* Host build of lsnet.h for test_lsnet.py (-DLS_SEATS, -DLS_PADW). stdin, one command per line:
 *   seats N        START's seed for an N-seat room
 *   rx HEX         those bytes in the FIFO, then one ls_rx() read
 *   ov HEX         those bytes in the FIFO, the next LSR read reporting an overrun (bytes lost after them)
 *   take           every run whose bundle is in is played
 *   v FLAGS        v2 v3 every (0/1 each)
 *   pad HEX        a step: S.local, ls_offer(), and the run is played if its bundle is in
 *   up HEX INFO    ls_send() of that pad and info at the current run
 *   dcd N          the modem's carrier (MSR bit 7) from now on: 1 up (the default), 0 lost
 *   dcdseq BITS HEX the carrier on the next MSR reads, one per character (0 low, 1 up), then dcd's again; HEX
 *                  in the FIFO with the last of them
 *   wait           ls_wait() for the current run's bundle: only with the bundle in or the carrier lost (else it spins)
 *   leave N        (-DLS_PADW=12) LS_LEAVE_OF from now on: 1 our player leaves, 0 not
 *   tx             ls_tx(): the up queue's next FIFO window (-DLS_PADW=12; a pad or slot is HEX of its bytes)
 *   part P HEX     (-DLS_PARTS) ls_part(P) from now on
 *   r2 HEX         (-DLS_READ2) those bytes in the FIFO, then ls_read2(): the second read in a field
 *   busy HEX       (-DLS_READ2) those bytes in the FIFO, then ls_read2() as if it interrupted the main context's ls_rx
 *   read           ls_rx() with nothing new in the FIFO
 *   mark N         prints "M N" (where a field ends, among the bundles)
 *   probe HEX      (-DLS_LAG_PROBE) the hook's watched value from now on
 *   hold N         (-DLS_FREEZE) ls_hold() until its N-th ask; prints "H asks waiting io run rx_next" (waiting: the
 *                  asks ls_waiting() said yes to; io: UART reads and writes meanwhile)
 * stdout: "B run pads" per bundle consumed, "T bytes" per command that sent, then
 * "E rx_bad resets v2 v3 every seats in_wait after": in_wait the MSR reads ls_waiting() said yes to, after its answer at
 * the end (-1 -1 without -DLS_FREEZE). -DLS_DROP_RESETS builds it as a hook that resets on a lost call. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LS_HOST
static unsigned char fifo[4096];
static int fifo_head, fifo_tail, resets, overrun, dcd = 1;
static char seq[64], later[8192], *seq_at = "";
static unsigned char tx[4096];
static int ntx;

static void hex_in(const char *h);
static int waiting_now(void);
static int in_wait, io;

static unsigned char ls_rd(int r)
{
    io++;
    if (r == 20) {
        r = overrun;
        overrun = 0;
        return 0x60 | (fifo_head != fifo_tail) | (r ? 2 : 0);
    }
    if (r == 24) {
        in_wait += waiting_now();
        if (!*seq_at)
            return dcd ? 0x80 : 0;
        r = *seq_at++ == '1' ? 0x80 : 0;
        if (!*seq_at)
            hex_in(later);
        return (unsigned char)r;
    }
    return fifo_head != fifo_tail ? fifo[fifo_tail++] : 0;
}

static void ls_wr(unsigned char v)
{
    io++;
    tx[ntx++] = v;
}

static void ls_sysres(void);
static int leave;
#define LS_LEAVE_OF(pad) leave
#ifdef LS_LAG_PROBE
static unsigned long probe_val;
#define LS_PROBE probe_val
#endif

#include "../lsnet.h"

#if LS_PADW != LS_TRANSPORT
static unsigned long ls_hash(void)
{
    return 0x2A;
}
#endif

#ifdef LS_PARTS
static unsigned long parts[4];

static unsigned long ls_part(int p)
{
    return parts[p];
}
#endif

#ifdef LS_FREEZE
static int waiting_now(void)
{
    return ls_waiting();
}

static int hold_left, hold_asks, hold_waiting;

static int hold_done(void)
{
    hold_asks++;
    hold_waiting += ls_waiting();
    return --hold_left <= 0;
}
#else
static int waiting_now(void)
{
    return 0;
}
#endif

static void ls_sysres(void)
{
    resets++;
    S.st = LS_IDLE;
}

static void hex_in(const char *h)
{
    unsigned int b;

    while (sscanf(h, "%2x", &b) == 1) {
        fifo[fifo_head++] = (unsigned char)b;
        h += 2;
    }
}

static void consume(unsigned long to)
{
    int i;

    while (S.run < to && S.run < S.rx_next) {
        printf("B %lu ", S.run);
        for (i = 0; i < S.seats; i++) {
#if LS_PADW == LS_TRANSPORT
            int k;
            for (k = 0; k < LS_PADW; k++)
                printf("%02x", ls_pad_of(i).b[k]);
#else
            printf(LS_PADW == 2 ? "%04x" : "%02x", ls_pad_of(i));
#endif
        }
        printf("\n");
        S.run++;
    }
}

static void flush_tx(void)
{
    int i;

    if (!ntx)
        return;
    printf("T ");
    for (i = 0; i < ntx; i++)
        printf("%02x", tx[i]);
    printf("\n");
    ntx = 0;
}

#if LS_PADW == LS_TRANSPORT
static ls_pad pad_in(const char *h)
{
    ls_pad p;
    unsigned int b, k;

    memset(&p, 0, sizeof p);
    for (k = 0; k < LS_PADW && sscanf(h + 2 * k, "%2x", &b) == 1; k++)
        p.b[k] = (unsigned char)b;
    return p;
}
#else
#define pad_in(h) ((ls_pad)strtoul((h), NULL, 16))
#endif

int main(void)
{
    char line[8192], arg[8192];
    unsigned int a, b, c;

    S.up_run = ~0UL;
    S.lo = LS_NONE;
    while (fgets(line, sizeof(line), stdin)) {
        if (sscanf(line, "seats %u", &a) == 1) {
            ls_take_seed((unsigned long)LS_MAGIC << 16 | a << 8 | LS_PADW);
        } else if (sscanf(line, "ov %8191s", arg) == 1) {
            hex_in(arg);
            overrun = 1;
        } else if (sscanf(line, "rx %8191s", arg) == 1) {
            hex_in(arg);
            ls_rx();
#ifdef LS_READ2
        } else if (sscanf(line, "r2 %8191s", arg) == 1) {
            hex_in(arg);
            ls_read2();
        } else if (sscanf(line, "busy %8191s", arg) == 1) {
            hex_in(arg);
            LS_RXING = 1;
            ls_read2();
            LS_RXING = 0;
#endif
        } else if (!strncmp(line, "read", 4)) {
            ls_rx();
        } else if (sscanf(line, "mark %u", &a) == 1) {
            printf("M %u\n", a);
        } else if (!strncmp(line, "take", 4)) {
            consume(S.rx_next);
        } else if (sscanf(line, "v %u %u %u", &a, &b, &c) == 3) {
            S.v2 = (unsigned char)a;
            S.v3 = (unsigned char)b;
            S.every = (unsigned char)c;
        } else if (sscanf(line, "pad %8191s", arg) == 1) {
            S.local = pad_in(arg);
            ls_offer();
            consume(S.run + 1);
        } else if (sscanf(line, "up %8191s %x", arg, &b) == 2) {
            ls_send(pad_in(arg), (unsigned char)b);
        } else if (sscanf(line, "dcdseq %63s %8191s", seq, later) == 2) {
            seq_at = seq;
#ifdef LS_PARTS
        } else if (sscanf(line, "part %u %x", &a, &b) == 2) {
            parts[a & 3] = b;
#endif
#ifdef LS_LAG_PROBE
        } else if (sscanf(line, "probe %x", &a) == 1) {
            probe_val = a;
#endif
        } else if (sscanf(line, "leave %u", &a) == 1) {
            leave = (int)a;
#if LS_PADW == LS_TRANSPORT
        } else if (!strncmp(line, "tx", 2)) {
            ls_tx();
#endif
        } else if (sscanf(line, "dcd %u", &a) == 1) {
            dcd = (int)a;
        } else if (!strncmp(line, "wait", 4)) {
            ls_wait();
#ifdef LS_FREEZE
        } else if (sscanf(line, "hold %u", &a) == 1) {
            hold_left = (int)a;
            hold_asks = hold_waiting = 0;
            b = (unsigned int)io;
            ls_hold(hold_done);
            printf("H %d %d %d %lu %lu\n", hold_asks, hold_waiting, io - (int)b, S.run, S.rx_next);
#endif
        }
        flush_tx();
    }
#ifdef LS_FREEZE
    printf("E %u %d %u %u %u %u %d %d\n", S.aux[LS_RX_BAD], resets, S.v2, S.v3, S.every, S.seats, in_wait, ls_waiting());
#else
    printf("E %u %d %u %u %u %u -1 -1\n", S.aux[LS_RX_BAD], resets, S.v2, S.v3, S.every, S.seats);
#endif
    return 0;
}
