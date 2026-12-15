/* The lockstep transport every game hook includes; the wire is helper/sbhelper.py's (ls_up, ls_down, LsDownParser).
 * The hook defines LS_SEATS (1-10), LS_PADW (bytes per pad) and as needed LS_QN, LS_TX_MASKED (its UART work also runs
 * in an interrupt), LS_KEEPALIVE (LS_KEEPALIVE_INFO LS_STALL: the helper then allows a load's masked VBL a while),
 * LS_EARLY_WAIT (it may wait in its pad read, before the step), LS_RX_ATTR,
 * LS_IO_INLINE, LS_SENDS_SYNC (S.local may be LS_PAD_SYNC), LS_DROP_RESETS (a call lost in a wait resets the console),
 * LS_NO_GUARD (no return to Aether and no Lite reboot: ls_sysres stops the console),
 * LS_PARTS (it defines ls_part(p) too: the check word's parts 1-3, helper LS_PARTS), LS_FREEZE (its interrupt work
 * asks ls_waiting(); ls_hold() holds a step unmasked), LS_READ2 (its mid-field interrupt calls ls_read2(): the FIFO is
 * read twice a field, and the helper's window shortens), and under HARNESS LS_MB (LS_PADLOG); then ls_hash(), whose low
 * 6 bits go up every 4th run. S.local is active high, Start A C B in bits 3-0 of its first byte. LS_PADW LS_TRANSPORT:
 * a slot of the game's own bytes, not a pad; the hook defines LS_LEAVE_OF(pad) and sends no hash, and up packets queue
 * for the FIFO (ls_tx). LS_LAG_PROBE (PROBE=1 builds only) with the hook's LS_PROBE, a watched game value: the
 * runs since it last changed (63: 63 or more) go up in the drops slot every other rotation (helper LS_CAP_PROBE). */

#ifndef LS_QN
#define LS_QN 32
#endif
#ifndef LS_RX_ATTR
#define LS_RX_ATTR
#endif
#define LS_FN static __attribute__((unused))
#ifdef LS_IO_INLINE
#define LS_IO
#else
#define LS_IO __attribute__((noinline))
#endif

#define LS_MAGIC    0x4C53          /* START's seed: LS_MAGIC << 16 | seats << 8 | LS_PADW */
#define LS_SYNC     0xA5            /* a bundle (down); our packets before a span of 0 (v1) */
#define LS_UPSYNC   0xA6            /* our packets once a span of 0 came (v2) */
#define LS_SPAN     0xA7            /* bundles equal to the last one (down) */
#define LS_RATE     0xA8            /* how often we send (down): A8 | frame | runs (1 or LS_UPK) | chk */
#define LS_RESET    0xA9            /* the helper: reset the console (A9 52 53 9E) */
#define LS_UPSYNC3  0xA4            /* our packets once a RATE came (v3): LEAD before the check */
#define LS_NONE     31              /* LEAD: fewest bundles held at a step since our last packet (NONE: no step) */
#define LS_EVERY    0x20            /* LEAD: we send every run */
#define LS_RESETS   0x40            /* LEAD: we take RESET */
#define LS_LEAVING  0x80            /* LEAD: this pad is A+B+C+Start: our player leaves the game (the helper idles it) */
#define LS_STALL    0x80            /* info: we wait for this run's bundle */
#define LS_VALID    0x40            /* info: the low 6 bits are S.aux[run & 3], or the check at run & 3 == 0 */
#define LS_CAP_PARTS 0x01           /* info without LS_VALID (a wait's packets): the check is in parts (helper LS_CAP_PARTS) */
#define LS_CAP_READ2 0x02           /* ... the FIFO is read twice a field (helper LS_CAP_READ2: a shorter window) */
#define LS_CAP_PROBE 0x04           /* ... and run & 7 == 6 carries the probe's age, not drops (helper LS_CAP_PROBE) */
#define LS_UPK      5               /* an unchanged pad goes up every LS_UPK runs (helper LS_UPK) */
#define LS_STALLS   1               /* S.aux indexes, as helper LS_AUX */
#define LS_DROPS    2
#define LS_RX_BAD   3
#define LS_TRANSPORT 12             /* helper LS_TRANSPORT: the slot's bytes; its seat never gets its own slot back */

#if LS_PADW == 2
typedef unsigned short ls_pad;
#define LS_PAD_SYNC   0xFFFF        /* helper LS_SYNC, LS_ABSENT: pads no player can send */
#define LS_PAD_ABSENT 0xFFFE
#define LS_LEAVE      0x0F00        /* Start A C B */
#elif LS_PADW == LS_TRANSPORT
typedef union { unsigned char b[16]; unsigned int w[4]; } ls_pad;      /* 16 bytes: rows index by shifts */
#ifndef LS_LEAVE_OF
#error "a transport hook defines LS_LEAVE_OF(pad): when its player leaves"
#endif
#ifdef LS_KEEPALIVE
#error "no keepalive at the transport width"
#endif
#else
typedef unsigned char ls_pad;
#define LS_PAD_SYNC   0xFF
#define LS_PAD_ABSENT 0xFE
#define LS_LEAVE      0x0F
#endif
#if LS_SEATS > 8
typedef unsigned short ls_mask;
#else
typedef unsigned char ls_mask;
#endif

enum { LS_IDLE, LS_GOT_SYNC, LS_GOT_SPAN, LS_MASK_LO, LS_MASK_HI, LS_PAD_HI, LS_PAD_LO, LS_BUNDLE_CHK, LS_COUNT,
       LS_SPAN_CHK, LS_RESET1 };

/* run first and armed at +5: rig scripts read them. Byte fields at +4..+15: SH-2 reaches bytes only there. */
static struct {
    unsigned long run;
    unsigned char seats, armed, st, k, c, rate, v2, v3, every, lo, waited, upk;
    ls_mask rem, extra;             /* extra: mask bits past the room's seats */
    unsigned short aux[4];          /* sent in turn after the hash: [0] unused */
    ls_pad local, up_pad;           /* this run's pad; the pad of the last run that went up */
    unsigned long rx_next, up_run;
#ifdef LS_KEEPALIVE
    unsigned char quiet;            /* fields since our last packet */
#endif
#if defined(LS_LAG_PROBE) && defined(LS_PROBE)
    unsigned long probe_v, probe_run;
#endif
#if LS_PADW == LS_TRANSPORT
    unsigned char pb, txh, txt, txq[32];    /* the slot byte being read; the up queue (an up packet is 17 bytes) */
    unsigned long rxn, txn, ovr;            /* bytes read and written, overruns */
#endif
    ls_pad q[LS_QN][LS_SEATS], last[LS_SEATS], cur[LS_SEATS];
#ifdef LS_READ2
    unsigned char rxing;            /* the main context is in ls_rx: ls_read2() leaves the FIFO to it */
    unsigned char r2;               /* a second read has run (or the hook reads more often): LS_CAP_READ2 */
#endif
} S;

#if LS_PADW != LS_TRANSPORT
LS_FN unsigned long ls_hash(void);
#endif

/* 32 bits to the 6 a check carries. */
LS_FN unsigned long ls_fold(unsigned long v)
{
    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

#ifdef LS_READ2
#define LS_CAP_R2 (*(volatile unsigned char *)&S.r2 ? LS_CAP_READ2 : 0)
#define LS_RXING (*(volatile unsigned char *)&S.rxing)
#else
#define LS_CAP_R2 0
#endif
#if defined(LS_LAG_PROBE) && defined(LS_PROBE)
#define LS_PROBE_CAP LS_CAP_PROBE
#define LS_PROBE_SLOT(r) (((r) & 7) == 6)
#define LS_AUX_OF(r) (LS_PROBE_SLOT(r) ? ls_probe_age() : S.aux[(r) & 3])
/* Saturated, not wrapped: a change the helper never saw reads as old, never as a later one. */
LS_FN unsigned long ls_probe_age(void)
{
    unsigned long a = S.run - S.probe_run;

    return a < 63 ? a : 63;
}
#else
#define LS_PROBE_CAP 0
#define LS_PROBE_SLOT(r) 0
#define LS_AUX_OF(r) S.aux[(r) & 3]
#endif
#ifdef LS_PARTS
#define LS_CAPS (LS_CAP_PARTS | LS_CAP_R2 | LS_PROBE_CAP)
LS_FN unsigned long ls_part(int p);
/* The check at run & 3 == 0 is part (run >> 2) & 3: 0 ls_hash(), 1 fields per frame, 2 a field count, 3 the CD status. */
LS_FN unsigned long ls_check(void)
{
    int p = (int)(S.run >> 2) & 3;

    return p ? ls_fold(ls_part(p)) : ls_hash();
}
#else
#define LS_CAPS (LS_CAP_R2 | LS_PROBE_CAP)
#define ls_check ls_hash
#endif

#define LS_UART  ((volatile unsigned char *)0x25895001)    /* 16550, registers 4 bytes apart */
#define LS_QUIRK (*(volatile unsigned char *)0x2582503D)
#define LS_RBR 0
#define LS_THR 0
#define LS_LSR 20
#define LS_MSR 24

#if defined(HARNESS)
/* Rx head (driver), rx tail, tx head; rx ring +0x10, tx ring +0x90. */
#define LS_MBP ((volatile unsigned char *)(LS_MB))
LS_FN unsigned char ls_rd(int r)
{
    unsigned char v;

    if (r != LS_RBR)
        return r == LS_LSR ? 0x60 | (LS_MBP[0] != LS_MBP[1]) : 0x80;
    v = LS_MBP[0x10 + LS_MBP[1]];
    LS_MBP[1] = (LS_MBP[1] + 1) & 0x7F;
    return v;
}

LS_FN void ls_wr(unsigned char v)
{
    LS_MBP[0x90 + LS_MBP[2]] = v;
    LS_MBP[2] = (LS_MBP[2] + 1) & 0x3F;
}
#define LS_SNAP() do { if (LS_MBP[0x151]) { LS_MBP[0x150] = 1; while (LS_MBP[0x150]) ; } } while (0)
#elif !defined(LS_HOST)
LS_FN unsigned char LS_IO ls_rd(int r)
{
    unsigned char v = LS_UART[r];
    LS_QUIRK = 0;
    return v;
}

LS_FN void LS_IO ls_wr(unsigned char v)
{
    LS_UART[LS_THR] = v;
    LS_QUIRK = 0;
}
#define LS_SNAP()
#endif

#ifndef LS_HOST
LS_FN unsigned long ls_mask_irq(void)
{
    unsigned long sr;
    __asm__ volatile("stc sr,%0" : "=r"(sr));
    __asm__ volatile("ldc %0,sr" : : "r"(sr | 0xF0) : "memory");
    return sr;
}

LS_FN void ls_unmask_irq(unsigned long sr)
{
    __asm__ volatile("ldc %0,sr" : : "r"(sr) : "memory");
}

#define LS_MASK_ALL() __asm__ volatile("stc sr,r0\n\tor #0xF0,r0\n\tldc r0,sr" : : : "r0", "memory")
#define LS_R8(a) (*(volatile unsigned char *)(a))
#define LS_W8(a, v) (*(volatile unsigned char *)(a) = (v))
#define LS_R16(a) (*(volatile unsigned short *)(a))
#define LS_R32(a) (*(volatile unsigned long *)(a))
#define LS_W16(a, v) (*(volatile unsigned short *)(a) = (v))
#define LS_W32(a, v) (*(volatile unsigned long *)(a) = (v))
#define LS_JMP(a) do { __asm__ volatile("jmp @%0\n\tnop" : : "r"(a)); __builtin_unreachable(); } while (0)
#endif

#if !defined(LS_HOST) || defined(LS_HOST_SYSRES)
#define LS_IGR_EXECDMP 0x0600026C   /* Aether's in-game-reset guard is installed when SYS_EXECDMP points at it */
#define LS_IGR_GUARD   0x060003C0
#ifdef LS_IGR_DIAG
#include "igrdiag.h"
/* "IGR3 guard sum first last" (Aether's stub home 0x06002800-0x06002D47) to the helper before the leave; then ~0.2 s
 * more, so the modem has sent it before a SYSRES hangs up. */
LS_FN void __attribute__((noinline)) ls_igr_diag(void)
{
    char o[IGR_DIAG_MAX];
    unsigned int v[4], s = 0, t;
    int i, n;

    for (i = 0; i < 0x152; i++)
        s += (unsigned int)LS_R32(0x06002800 + 4 * i);
    v[0] = (unsigned int)LS_R32(LS_IGR_EXECDMP);
    v[1] = s;
    v[2] = (unsigned int)LS_R32(0x06002800);
    v[3] = (unsigned int)LS_R32(0x06002D44);
    n = igr_diag_fmt(o, '3', v, 4);
    for (i = 0; i < n; i++) {
        for (t = 200000; t && !(ls_rd(LS_LSR) & 0x20); t--)
            ;
        ls_wr((unsigned char)o[i]);
    }
    for (t = 200000; t && !(ls_rd(LS_LSR) & 0x40); t--)
        ;
    for (t = 0x200000; t; t--)
        __asm__ volatile("");
}
#endif
#ifndef LS_HALT
#define LS_HALT() for (;;)
#endif
#define LS_STOP_COLOUR 0x021F       /* orange: no colour Aether's return shows */
#ifndef LS_NO_GUARD
#define LS_LITE_MARK 0x4C495445UL   /* "LITE", then its complement, at the guard's home: the switchboard's (#20) */
/* SMPC SYSRES (the disc boots again), a pending INTBACK broken first, after V-BLANK-IN and six lines (300 us); sent
 * again only while the console still runs, three times at most. Returns if it never took. */
LS_FN void __attribute__((noinline)) ls_reboot(void)
{
    unsigned long t;
    int tries, k;
    unsigned short v, last;

    for (tries = 0; tries < 3; tries++) {
        for (t = 400000; t && (LS_R8(0x20100063) & 1); t--)
            ;
        if (LS_R8(0x20100061) & 0x20) {
            LS_W8(0x20100001, 0x40);
            for (t = 400000; t && (LS_R8(0x20100063) & 1); t--)
                ;
        }
        for (t = 0x100000; t && (LS_R16(0x25F80004) & 8); t--)
            ;
        for (t = 0x100000; t && !(LS_R16(0x25F80004) & 8); t--)
            ;
        for (t = 0x100000, k = 0, last = 0; t && k < 6; t--, last = v)
            k += (v = LS_R16(0x25F80004) & 4) && !last;
        LS_W8(0x20100063, 1);
        LS_W8(0x2010001F, 0x0D);
        for (t = 0x1000000; t; t--)
            __asm__ volatile("");
    }
}
#endif
/* RESET from the helper, a leave or a lost call: back to Aether through its guard, keeping the call (its stub takes a
 * set HIRQ DCHG for a lid exit, so clear it first); with no guard, the Lite mark reboots the disc; else, or if that
 * did not take, the console stops on a solid colour. Never returns. */
LS_FN void __attribute__((noinline, noreturn)) ls_sysres(void)
{
    unsigned long g = LS_IGR_GUARD;

    LS_MASK_ALL();
#ifdef LS_IGR_DIAG
    ls_igr_diag();
#endif
    __asm__("" : "+r"(g));
#ifndef LS_NO_GUARD
    if (LS_R32(g - (LS_IGR_GUARD - LS_IGR_EXECDMP)) == g) {
        LS_W16(0x25890008, (unsigned short)~0x0020);
        LS_JMP(g);
    }
    if (LS_R32(g) == LS_LITE_MARK && LS_R32(g + 4) == (~LS_LITE_MARK & 0xFFFFFFFFUL))
        ls_reboot();
#endif
    LS_W32(0x25F800AC, 0x0003FFFF);         /* back screen: one colour, the last word of VDP2 VRAM */
    LS_W16(0x25E7FFFE, LS_STOP_COLOUR);
    LS_W16(0x25F80020, 0);                  /* BGON: no scroll screen */
    LS_W32(0x25F800F0, 0);                  /* PRISA-PRISD: no sprite */
    LS_W32(0x25F800F4, 0);
    LS_W16(0x25F800EC, 0);                  /* CCCTL */
    LS_HALT();
}

static unsigned char ls_lv;
/* From a vblank, A+B+C+Start held or not: held two fields in a row in a session leaves at once (no sync). */
LS_FN void ls_leave_watch(int held)
{
    if (!held || !S.seats)
        ls_lv = 0;
    else if (++ls_lv >= 2)
        ls_sysres();
}
#endif

LS_FN unsigned char __attribute__((noinline)) ls_chk(unsigned char a, unsigned char b)
{
    return (unsigned char)(((a << 1) | (a >> 7)) ^ b);
}

/* START's seed: the room's seats, if it is a session of this game's wire. */
LS_FN int ls_seed_seats(unsigned long d)
{
    int n = (d >> 8) & 0xFF;

    return (d >> 16) == LS_MAGIC && (d & 0xFF) == LS_PADW && n >= 1 && n <= LS_SEATS ? n : 0;
}

LS_FN int ls_take_seed(unsigned long d)
{
    int i, n = ls_seed_seats(d);

    S.seats = (unsigned char)n;
    S.extra = (ls_mask)~0U;
    for (i = 0; i < n; i++)                 /* no shift by a variable: SH-2's is libgcc's */
        S.extra <<= 1;
    return n;
}

/* A bundle: A5 | frame & FF | mask of changed seats (1-8, then 9-10 past 8 seats) | each changed pad, high byte first |
   chk. A span: A7 | frame | n | chk, n bundles equal to the last (n 0: the helper takes A6). A rate: A8 | frame |
   runs | chk. The byte after any A9 is taken as RESET's second, so the helper puts a 00 after a packet ending A9. */
LS_FN void LS_RX_ATTR ls_rx_byte(unsigned char b)
{
    int i, k, st = S.st;
    unsigned long n;
    unsigned char c = S.c;

    S.c = ls_chk(st <= LS_GOT_SPAN ? 0x5A : c, b);     /* dead in the states that take no check */
    if (st <= LS_GOT_SPAN) {
        if (st && b == (unsigned char)S.rx_next && S.rx_next - S.run < LS_QN) {
            st = st == LS_GOT_SYNC ? LS_MASK_LO : LS_COUNT;
        } else {
            st = b == LS_SYNC ? LS_GOT_SYNC : b == LS_SPAN || b == LS_RATE ? LS_GOT_SPAN :
                 b == LS_RESET ? LS_RESET1 : LS_IDLE;
            S.rate = b == LS_RATE;
        }
    } else if (st >= LS_RESET1) {
        st = b == (st == LS_RESET1 ? 0x52 : st == LS_RESET1 + 1 ? 0x53 : 0x9E) ? st + 1 : LS_IDLE;
        if (st == LS_RESET1 + 3)
            ls_sysres();
    } else if (st <= LS_MASK_HI) {
#if LS_SEATS > 8
        if (b & (ls_mask)(st == LS_MASK_LO ? S.extra : S.extra >> 8)) {
#else
        if (b & S.extra) {
#endif
            st = LS_IDLE;
            S.aux[LS_RX_BAD]++;
            goto out;
        }
#if LS_SEATS > 8
        if (st == LS_MASK_HI) {
            S.rem |= (ls_mask)(b << 8);
        } else {
            S.rem = b;
            if (S.seats > 8) {
                st = LS_MASK_HI;
                goto out;
            }
        }
#else
        S.rem = b;
#endif
        for (i = 0; i < LS_SEATS; i++)
            S.cur[i] = S.last[i];
        S.k = 0;
#if LS_PADW == LS_TRANSPORT
        S.pb = 0;
#endif
        st = S.rem ? LS_PAD_HI : LS_BUNDLE_CHK;
    } else if (st <= LS_PAD_LO) {
        ls_mask r = S.rem;

        k = S.k;
        while (!(r & 1)) {
            r >>= 1;
            k++;
        }
#if LS_PADW == 2
        if (st == LS_PAD_HI) {
            S.cur[k] = (ls_pad)(b << 8);
            st = LS_PAD_LO;
        } else {
            S.cur[k++] |= b;
            r >>= 1;
            st = r ? LS_PAD_HI : LS_BUNDLE_CHK;
        }
#elif LS_PADW == LS_TRANSPORT
        S.cur[k].b[S.pb] = b;
        if (++S.pb == LS_PADW) {
            S.pb = 0;
            k++;
            r >>= 1;
            st = r ? LS_PAD_HI : LS_BUNDLE_CHK;
        }
#else
        S.cur[k++] = b;
        r >>= 1;
        st = r ? LS_PAD_HI : LS_BUNDLE_CHK;
#endif
        S.rem = r;
        S.k = (unsigned char)k;
    } else if (st == LS_COUNT) {
        S.k = b;
        st = LS_SPAN_CHK;
    } else {
        i = st;
        st = LS_IDLE;
        if (b != c) {
            S.aux[LS_RX_BAD]++;
        } else if (i == LS_BUNDLE_CHK) {    /* stored as a span of 1 */
            for (i = 0; i < LS_SEATS; i++)
                S.last[i] = S.cur[i];
            k = 1;
            goto store;
        } else if (S.rate) {
            S.v2 = S.v3 = 1;
            S.every = S.k == 1;
        } else {
            k = S.k;
            if (!k)
                S.v2 = 1;
store:
            for (n = S.rx_next; k && n - S.run < LS_QN; k--, n++)
                for (i = 0; i < LS_SEATS; i++)
                    S.q[n % LS_QN][i] = S.last[i];
            S.rx_next = n;
        }
    }
out:
    S.st = (unsigned char)st;
}

/* LSR. An overrun lost bytes after those the FIFO holds: they go too, and the parser resyncs after the gap. */
LS_FN unsigned char __attribute__((noinline)) ls_lsr(void)
{
    unsigned char s = ls_rd(LS_LSR);

    if (s & 2) {
        S.aux[LS_RX_BAD]++;
#if LS_PADW == LS_TRANSPORT
        S.ovr++;
#endif
        S.st = LS_IDLE;
        while (ls_rd(LS_LSR) & 1)
            (void)ls_rd(LS_RBR);
        s &= ~1;
    }
    return s;
}

#if LS_PADW == LS_TRANSPORT
/* The FIFO takes up to 16 queued bytes once it says empty. */
LS_FN void ls_tx(void)
{
    int n = 16;

    if (S.txh == S.txt || !(ls_lsr() & 0x20))
        return;
    while (n-- && S.txh != S.txt) {
        ls_wr(S.txq[S.txt++ & 31]);
        S.txn++;
    }
}
#endif

LS_FN void ls_rx(void)
{
    int n = 48;

#ifdef LS_READ2
    LS_RXING = 1;
#endif
    while (n-- && (ls_lsr() & 1)) {
        ls_rx_byte(ls_rd(LS_RBR));
#if LS_PADW == LS_TRANSPORT
        S.rxn++;
#endif
    }
#if LS_PADW == LS_TRANSPORT
    ls_tx();
#endif
#ifdef LS_READ2
    LS_RXING = 0;
#endif
}

#ifdef LS_READ2
/* The second FIFO read of a field (#20, B1 point 5), from the hook's mid-field interrupt: it only fills the queue
   sooner, so a bundle is never played at another run. An interrupt that lands inside the main context's ls_rx() reads
   nothing (the parser is that read's); with no session (no seats), nothing either. The cap goes up only once one has
   run, so a hook whose interrupt never fires keeps the helper's full window. */
LS_FN void ls_read2(void)
{
    if (!S.seats)
        return;
    S.r2 = 1;
    if (!LS_RXING)
        ls_rx();
}
#endif

#if LS_PADW == LS_TRANSPORT
/* A byte for the up queue (full: the FIFO drains and the down bytes are read meanwhile). */
LS_FN unsigned char __attribute__((noinline)) ls_out(unsigned char c, unsigned char b)
{
    long i;

    for (i = 200000; i && (unsigned char)(S.txh - S.txt) >= sizeof S.txq; i--)
        ls_rx();
    S.txq[S.txh++ & 31] = b;
    return ls_chk(c, b);
}

LS_FN int ls_pad_ne(const ls_pad *a, const ls_pad *b)
{
    return a->w[0] != b->w[0] || a->w[1] != b->w[1] || a->w[2] != b->w[2];
}

/* An up packet: sync | run & FF | the slot | info | (v3) LEAD | chk, queued for ls_tx. */
LS_FN void ls_send(ls_pad pad, unsigned char info)
{
    unsigned char c;
    int i;
#ifdef LS_TX_MASKED
    unsigned long sr = ls_mask_irq();
#endif

    (void)ls_out(0, S.v3 ? LS_UPSYNC3 : S.v2 ? LS_UPSYNC : LS_SYNC);
    c = ls_out(0x5A, (unsigned char)S.run);
    for (i = 0; i < LS_PADW; i++)
        c = ls_out(c, pad.b[i]);
    c = ls_out(c, info);
    if (S.v3) {
        i = S.lo | (S.every ? LS_EVERY : 0) | LS_RESETS | (LS_LEAVE_OF(pad) ? LS_LEAVING : 0);
        c = ls_out(c, (unsigned char)i);
        S.lo = LS_NONE;
    }
    (void)ls_out(0, c);
    ls_tx();
#ifdef LS_TX_MASKED
    ls_unmask_irq(sr);
#endif
}
#else
LS_FN unsigned char __attribute__((noinline)) ls_out(unsigned char c, unsigned char b)
{
    ls_wr(b);
    return ls_chk(c, b);
}

/* An up packet: sync | run & FF | pad, high byte first | info | (v3) LEAD | chk. */
LS_FN void ls_send(ls_pad pad, unsigned char info)
{
    unsigned char c;
    int i;
#ifdef LS_TX_MASKED
    unsigned long sr = ls_mask_irq();
#endif

    for (i = 20000; i && !(ls_lsr() & 0x20); i--)
        ;
    ls_wr(S.v3 ? LS_UPSYNC3 : S.v2 ? LS_UPSYNC : LS_SYNC);
    c = ls_out(0x5A, (unsigned char)S.run);
#if LS_PADW == 2
    c = ls_out(c, (unsigned char)(pad >> 8));
#endif
    c = ls_out(ls_out(c, (unsigned char)pad), info);
    if (S.v3) {
        c = ls_out(c, S.lo | (S.every ? LS_EVERY : 0) | LS_RESETS | ((pad & LS_LEAVE) == LS_LEAVE
#ifdef LS_SENDS_SYNC
                                                                    && pad != LS_PAD_SYNC
#endif
                                                                    ? LS_LEAVING : 0));
        S.lo = LS_NONE;
    }
    ls_wr(c);
#ifdef LS_TX_MASKED
    ls_unmask_irq(sr);
#endif
#ifdef LS_KEEPALIVE
    S.quiet = 0;
#endif
}
#endif

/* info 0: a step's packet, with S.aux[run & 3] or the hash; else LS_STALL, with neither (one may go before the run's
   step). The helper takes a run's first packet only: later ones carry the pad that one had. */
LS_FN void ls_send_up(unsigned char info)
{
    unsigned long v;

    if (S.up_run != S.run) {
        S.up_run = S.run;
        S.up_pad = S.local;
        S.waited = 0;
    }
    if (!info) {
#if LS_PADW == LS_TRANSPORT
        v = LS_AUX_OF(S.run);               /* no hash: each console runs its own side of a transport game */
        info = S.run & 3 ? LS_VALID | (v & 0x3F) : 0;
#else
        v = S.run & 3 ? LS_AUX_OF(S.run) : ls_check();
        info = LS_VALID | (v & 0x3F);
#endif
    }
    ls_send(S.up_pad, info);
}

#ifdef DIAG
/* Bench only: held about 2 s at one run, send D7 x4, a byte count and work RAM high (rig/sbdiag.py writes it to a
   file). */
LS_FN void ls_dump(void)
{
    static const unsigned char head[8] = { 0xD7, 0xD7, 0xD7, 0xD7, 0, 0x10, 0, 0 };   /* the byte count, 0x100000 */
    unsigned long a;

    for (a = 0x26000000 - 8; a < 0x26100000; a++) {
        while (!(ls_rd(LS_LSR) & 0x20))
            ;
        ls_wr(a < 0x26000000 ? head[a - (0x26000000 - 8)] : *(const volatile unsigned char *)a);
    }
}
#endif

LS_FN int ls_have(void)
{
    return S.rx_next > S.run;
}

LS_FN ls_pad ls_pad_of(int seat)
{
    return S.q[S.run % LS_QN][seat];
}

/* Read what has come, and note the fewest bundles held at a step for LEAD. */
LS_FN void ls_poll(void)
{
    ls_rx();
    if (S.rx_next - S.run < S.lo)
        S.lo = (unsigned char)(S.rx_next - S.run);
}

/* Once per run, S.local set: send it if it must go up (v2: changed, every LS_UPK runs, after a wait, or before
   one; else the helper plays the pad of the run before). */
LS_FN void ls_offer(void)
{
#if defined(LS_LAG_PROBE) && defined(LS_PROBE)
    unsigned long pv = (unsigned long)(LS_PROBE);

    if (pv != S.probe_v) {
        S.probe_v = pv;
        S.probe_run = S.run;
    }
#endif
#ifdef LS_PADLOG
    ((volatile unsigned short *)(LS_MBP + 0xD0))[S.run & 63] = S.local;
#endif
#ifdef LS_EARLY_WAIT
    if (S.v2 && S.up_run == S.run && !LS_PROBE_SLOT(S.run))     /* a wait in the pad read already sent it */
        ;
    else
#endif
#if LS_PADW == LS_TRANSPORT
    if (!S.v2 || S.every || !S.upk || ls_pad_ne(&S.local, &S.up_pad) || S.waited || S.rx_next <= S.run)
#else
    if (!S.v2 || S.every || !S.upk || S.local != S.up_pad || S.waited || S.rx_next <= S.run)
#endif
        ls_send_up(0);
    if (++S.upk == LS_UPK)
        S.upk = 0;
}

#ifdef LS_FREEZE
#define LS_WAITED (*(volatile unsigned char *)&S.waited)     /* an interrupt reads it */
#define LS_WAIT_IN() (LS_WAITED = 2)
#define LS_WAIT_OUT() (LS_WAITED = 1)
/* In ls_wait: an interrupt must not run game work then (the game's state moves only with runs). */
LS_FN int ls_waiting(void)
{
    return LS_WAITED == 2;
}

/* This run's step held, interrupts open, until done(): the hook's interrupt work asks ls_waiting() and moves no game
   state meanwhile. No UART access, so it races no interrupt's ls_rx(). */
LS_FN void ls_hold(int (*done)(void))
{
    LS_WAITED = 2;
    while (!done())
        ;
    LS_WAITED = 1;
}
#else
#define LS_WAIT_IN() (S.waited = 1)
#define LS_WAIT_OUT()
#endif

/* Until this run's bundle is in, or the call is gone: S.seats 0 (play on as the stock disc), or with LS_DROP_RESETS
 * SMPC SYSRES once the carrier reads low twice in a row. */
LS_FN void ls_wait(void)
{
    unsigned short spins = 0;
    unsigned char reps = 0;
#ifdef LS_DROP_RESETS
    unsigned char low = 0;
#endif
#ifdef DIAG
    unsigned char held = 0;
#endif

    S.aux[LS_STALLS]++;
#ifdef LS_EARLY_WAIT
    S.lo = 0;
#endif
    ls_send_up(LS_STALL | LS_CAPS);         /* v1: earns the helper's budget for this bundle */
    LS_WAIT_IN();
    for (;;) {
        ls_rx();
        if (S.rx_next > S.run) {
            LS_WAIT_OUT();
            if (S.v2)
                ls_send(S.up_pad, LS_CAPS);     /* the bundle came: the helper times its round trip */
            return;
        }
#ifdef LS_DROP_RESETS
        if (ls_rd(LS_MSR) & 0x80) {
            low = 0;
        } else if (++low == 2) {            /* low on two reads in a row: a one-read glitch is not a lost call */
            ls_sysres();
            S.seats = 0;
            LS_WAIT_OUT();
            return;
        }
#else
        if (!(ls_rd(LS_MSR) & 0x80)) {
            S.seats = 0;
            LS_WAIT_OUT();
            return;
        }
#endif
        if (++spins == 0x2000) {            /* about 30 ms of A-bus polls */
            spins = 0;
            if (!S.v2 || !(++reps & 15))    /* v2: every ~0.5 s, as every packet queues on a modem line */
                ls_send_up(LS_STALL | LS_CAPS);
#ifdef DIAG
            if (++held == 64)
                ls_dump();
#endif
        }
    }
}

/* A step's whole exchange: S.local goes up if it must, then this run's bundle is waited for. */
LS_FN void ls_next(void)
{
    ls_poll();
    ls_offer();
    if (!ls_have())
        ls_wait();
}

/* Lockstep starts: bytes from before it are dropped. */
LS_FN void ls_arm(void)
{
    while (ls_rd(LS_LSR) & 1)
        (void)ls_rd(LS_RBR);
    S.up_run = ~0UL;
    S.lo = LS_NONE;
    S.armed = 1;
}

#ifdef LS_KEEPALIVE
#ifndef LS_KEEPALIVE_INFO
#define LS_KEEPALIVE_INFO 0
#endif
/* Every field while nothing else went up: an old run the helper ignores, so it can tell a reset console. */
LS_FN void ls_keepalive(void)
{
    if (++S.quiet >= (S.v2 ? 30 : 8) && S.run >= 2) {
        S.run -= 2;                         /* in the vblank interrupt: no step sees it */
        ls_send(0, LS_KEEPALIVE_INFO);
        S.run += 2;
    }
}
#endif
