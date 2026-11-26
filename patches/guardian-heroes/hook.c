/* Guardian Heroes (USA) MK-81035 V1.002: online play from the offline six-player multitap read (NOTES.md).
 * Wire format and pacing: helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed), wire 2 (16-bit pads). */

typedef struct {
    unsigned char id, size;
    unsigned short data;            /* active low, as SBL delivers it */
} per_rec;

typedef int (*getper_fn)(per_rec **recs, unsigned char **ports);
typedef void (*step_fn)(void);
typedef int (*load_fn)(const char *name, void *addr);
#define SBL_GETPER ((getper_fn)0x060155C2)
#define PAD_STEP   ((step_fn)0x0600731A)
#define VBI_PLAY   ((step_fn)0x060042DA)
#define VBO_PLAY   ((step_fn)0x0600432E)
#define LOAD_FILE  ((load_fn)0x06009124)
#define NW_FREAD   ((int (*)(void *, int, void *, int))0x06012B94)    /* GFS_NwFread(handle, sectors, buf, bytes) */
#define NW_EXEC    ((int (*)(void *))0x06012E02)                      /* GFS_NwExecOne */
#define NW_STAT    ((void (*)(void *, int *, int *))0x06012D70)       /* GFS_NwGetStat(handle, &mode, &bytes) */
#define RNG_STATE  (*(volatile unsigned long *)0x0601D6A0)
#define FLAGS      (*(volatile unsigned char *)0x0601D6B4)     /* bit 7: this field was a dropped frame */
#define VBLANKS    (*(volatile unsigned long *)0x0601D6B8)     /* the game's timer; mkgh.py removed its vblank-in += 1 */
#define KEYCFG     ((volatile unsigned char *)0x0601DB2C)      /* 6 players x 8 button mappings, from the save */
#define PER_WAIT   (*(volatile unsigned char *)0x0602BF35)     /* pad reads the pad step still skips after a PER init */
#define REC_PTR    (*(per_rec *volatile *)0x0602BE3C)          /* where the pad step reads the records */
#define PORT_PTR   (*(unsigned char *volatile *)0x0602BE40)
#define OVL_BASE   ((unsigned long *)0x06060000)
#define OVL_CLEAR  ((unsigned long *)0x060F8000)               /* CHR.BIN data lives above */
#define DEMO_NAME  ((const char *)0x0601C0B4)                  /* "DEMO.BIN" in 0KRNL's overlay table */
#define MAILBOX    ((volatile unsigned long *)0x060033F8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define UART       ((volatile unsigned char *)0x25895001)      /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define SYNC    0xA5                /* a bundle (down), our packets before a span of 0 (v1) */
#define SPAN    0xA7                /* bundles equal to the last one (down) */
#define RATE    0xA8                /* how often we send (down): A8 | frame | runs (1 or UPK) | chk */
#define UPSYNC  0xA6                /* our packets once a span of 0 came (v2) */
#define UPSYNC3 0xA4                /* ... once a RATE came (v3): LEAD before the check */
#define NONE    31                  /* LEAD: fewest bundles held at a step since our last packet (NONE: no step) */
#define EVERY   0x20                /* LEAD: we send every run */
#define RESET   0xA9                /* the helper: reset the console (a switch or restart) */
#define RESETS  0x40                /* LEAD: we take RESET */
#define STALL   0x80
#define VALID   0x40
#define QN      32                  /* bundles held; the helper never sends one QN or more past our run */
#define UPK     5                   /* an unchanged pad goes up every UPK runs (helper LS_UPK) */
#define PLAYERS 6

/* bss lies in the IP tail, which ships as zeros and is copied fresh at every launch. Byte fields within the first 16
   bytes: SH-2 reaches bytes only at displacements 0-15. */
static struct {
    unsigned long run;                                           /* first: rig/gh6.py reads it (and armed) */
    unsigned char seats, armed, st, rem, k, c, extra, gap;     /* seats 0: play as the stock disc */
    unsigned char framed;                                        /* a main-loop frame completed since the last step */
    unsigned char in_vbo;
    unsigned char v2, v3, every, rate, lo, waited, upk;          /* upk: run % UPK */
    unsigned short stalls, drops, rx_bad, local, up_pad;         /* up_pad: the pad of the last run we sent */
    unsigned long rx_next, rtc_seed, spurious, sent, up_run;     /* sent: runs whose pad was considered for sending */
    const char *last_ovl;
    unsigned short q[QN][PLAYERS], last[PLAYERS], cur[PLAYERS];
    per_rec recs[12];
    unsigned char ports[4];
} S;

#ifdef HARNESS
/* rig/lsharness.py: a RAM mailbox in place of the UART, in IP code nothing runs after boot. Rx head (driver), rx tail,
   tx head; rx ring +0x10, tx ring +0x90. */
#define MB ((volatile unsigned char *)0x26002800)
static unsigned char rd(int r)
{
    unsigned char v;

    if (r != RBR)
        return r == LSR ? 0x60 | (MB[0] != MB[1]) : 0x80;
    v = MB[0x10 + MB[1]];
    MB[1] = (MB[1] + 1) & 0x7F;
    return v;
}

static void wr(unsigned char v)
{
    MB[0x90 + MB[2]] = v;
    MB[2] = (MB[2] + 1) & 0x3F;
}
#define PADLOG(run, pad) (((volatile unsigned short *)(MB + 0xD0))[(run) & 63] = (pad))     /* the pad each run took */
#else
#define PADLOG(run, pad)
static unsigned char rd(int r)
{
    unsigned char v = UART[r];
    QUIRK = 0;
    return v;
}

static void wr(unsigned char v)
{
    UART[THR] = v;
    QUIRK = 0;
}
#endif

static unsigned char chk(unsigned char a, unsigned char b)
{
    return (unsigned char)(((a << 1) | (a >> 7)) ^ b);
}

static unsigned long mask_irq(void)
{
    unsigned long sr;
    __asm__ volatile("stc sr,%0" : "=r"(sr));
    __asm__ volatile("ldc %0,sr" : : "r"(sr | 0xF0) : "memory");
    return sr;
}

static void restore_irq(unsigned long sr)
{
    __asm__ volatile("ldc %0,sr" : : "r"(sr) : "memory");
}

/* A bundle: A5 | frame & FF | mask of changed seats | each changed pad, high byte first | chk. A span: A7 | frame | n |
   chk, n bundles equal to the last one (n 0: the helper takes A6). */
/* RESET from the helper (a switch or restart): SMPC SYSRES, as the console's own reset; never returns. */
static void __attribute__((noinline, noreturn)) sysres(void)
{
    int i;

    __asm__ volatile("stc sr,r0\n\tor #0xF0,r0\n\tldc r0,sr" : : : "r0", "memory");
    for (i = 400000; i && (*(volatile unsigned char *)0x20100063 & 1); i--)
        ;
    *(volatile unsigned char *)0x20100063 = 1;
    *(volatile unsigned char *)0x2010001F = 0x0D;
    for (;;)
        ;
}

static void rx_byte(unsigned char b)
{
    int i;

    if (S.st == 0 || S.st == 1 || S.st == 6) {
        if (S.st && b == (unsigned char)S.rx_next && S.rx_next - S.run < QN) {
            S.c = chk(0x5A, b);
            S.st = S.st == 1 ? 2 : 7;
        } else {
            S.st = b == SYNC ? 1 : b == SPAN || b == RATE ? 6 : b == RESET ? 9 : 0;
            S.rate = b == RATE;
        }
    } else if (S.st >= 9) {                 /* RESET 52 53 check */
        S.st = b == (S.st == 9 ? 0x52 : S.st == 10 ? 0x53 : 0x9E) ? S.st + 1 : 0;
        if (S.st == 12)
            sysres();
    } else if (S.st == 2) {
        S.st = 0;
        if (b & S.extra) {
            S.rx_bad++;
            return;
        }
        S.rem = b;
        S.c = chk(S.c, b);
        for (i = 0; i < PLAYERS; i++)
            S.cur[i] = S.last[i];
        S.k = 0;
        S.st = b ? 3 : 5;
    } else if (S.st == 3 || S.st == 4) {
        while (!(S.rem & 1)) {
            S.rem >>= 1;
            S.k++;
        }
        S.c = chk(S.c, b);
        if (S.st == 3) {
            S.cur[S.k] = (unsigned short)(b << 8);
            S.st = 4;
        } else {
            S.cur[S.k++] |= b;
            S.rem >>= 1;
            S.st = S.rem ? 3 : 5;
        }
    } else if (S.st == 7) {                 /* a span's count, or a rate's runs */
        S.k = b;
        S.c = chk(S.c, b);
        S.st = 8;
    } else {
        i = S.st;
        S.st = 0;
        if (b != S.c) {
            S.rx_bad++;
            return;
        }
        if (i == 5) {
            for (i = 0; i < PLAYERS; i++)
                S.q[S.rx_next % QN][i] = S.last[i] = S.cur[i];
            S.rx_next++;
        } else if (S.rate) {
            S.v2 = S.v3 = 1;
            S.every = S.k == 1;
        } else {
            if (!S.k)
                S.v2 = 1;
            for (; S.k && S.rx_next - S.run < QN; S.k--, S.rx_next++)
                for (i = 0; i < PLAYERS; i++)
                    S.q[S.rx_next % QN][i] = S.last[i];
        }
    }
}

/* Only ever with interrupts masked, or from the vblank interrupts themselves. */
static void rx(void)
{
    int n = 48;
    unsigned char s;
    while (n-- && ((s = rd(LSR)) & 1)) {
        if (s & 2)
            S.rx_bad++;
        rx_byte(rd(RBR));
    }
}

static void send_pkt(unsigned short pad, unsigned char info)
{
    unsigned char p[7];
    unsigned long sr;
    int i, n = 6;

    p[0] = S.v3 ? UPSYNC3 : S.v2 ? UPSYNC : SYNC;
    p[1] = (unsigned char)S.run;
    p[2] = (unsigned char)(pad >> 8);
    p[3] = (unsigned char)pad;
    p[4] = info;
    if (S.v3) {
        p[5] = S.lo | (S.every ? EVERY : 0) | RESETS;
        S.lo = NONE;
        n = 7;
    }
    p[n - 1] = 0x5A;
    for (i = 1; i < n - 1; i++)
        p[n - 1] = chk(p[n - 1], p[i]);
    sr = mask_irq();
    for (i = 20000; i && !(rd(LSR) & 0x20); i--)
        ;
    for (i = 0; i < n; i++)
        wr(p[i]);
    restore_irq(sr);
}

/* The helper takes a run's first packet only: later ones for the same run carry the pad that one had. */
static void send_up(unsigned char info)
{
    unsigned long v;

    switch (S.run & 3) {
    case 0:
        v = RNG_STATE ^ VBLANKS;
        v ^= v >> 16;
        v ^= v >> 8;
        v ^= v >> 6;
        break;
    case 1: v = S.stalls; break;
    case 2: v = S.drops; break;
    default: v = S.rx_bad;
    }
    if (S.up_run != S.run) {
        S.up_run = S.run;
        S.up_pad = S.local;
        S.waited = 0;
    }
    send_pkt(S.up_pad, info | VALID | (v & 0x3F));
}

/* With every interrupt masked: the whole game, its interrupt work included, is frozen while this waits. */
static void wait_bundle(void)
{
    unsigned short spins = 0;
    unsigned char reps = 0;

    S.stalls++;
    send_up(STALL);                         /* v1: earns the helper's budget for this bundle */
    S.waited = 1;
    for (;;) {
        rx();
        if (S.rx_next > S.run) {
            if (S.v2)
                send_pkt(S.up_pad, 0);      /* the bundle came: the helper times its round trip */
            return;
        }
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            return;
        }
        if (++spins == 0x2000) {            /* about 30 ms of A-bus polls; nothing else counts while masked */
            spins = 0;
            if (!S.v2 || !(++reps & 15))    /* v2: every ~0.5 s, as every packet queues on a modem line */
                send_up(STALL);
        }
    }
}

/* Sends the next run's pad if it must go up (v2: changed, every UPK runs, after a wait, or before one; else the
   helper plays the pad before it), then waits for that run's bundle with every interrupt masked. */
static void next_bundle(void)
{
    unsigned long sr = mask_irq();

    rx();
    if (S.rx_next - S.run < S.lo)
        S.lo = (unsigned char)(S.rx_next - S.run);
    if (S.sent == S.run) {
        PADLOG(S.run, S.local);
        if (!S.v2 || S.every || !S.upk || S.local != S.up_pad || S.waited || S.rx_next <= S.run)
            send_up(0);
        if (++S.upk == UPK)
            S.upk = 0;
        S.sent++;
    }
    if (S.rx_next <= S.run)
        wait_bundle();
    restore_irq(sr);
}

/* In place of SBL's per-get, from the vblank-out pad read 0x060072F4 (which calls again while it returns non-zero). */
int hook_getper(per_rec **r, unsigned char **p)
{
    per_rec *was = *r;
    unsigned char *wasp = *p;
    int ret;

    *r = 0;                                 /* SBL only writes the pointers on the calls where it read the ports */
    ret = SBL_GETPER(r, p);
    if (!*r) {
        *r = was;
        *p = wasp;
    } else if (!ret && S.armed) {
        S.local = (*r)[0].size ? (unsigned short)~(*r)[0].data & 0xFFF8 : 0;
    }
    if (!ret && S.armed && PER_WAIT)
        PER_WAIT++;                         /* the caller takes one off per field; in a session it counts steps */
    if (ret || !*r)
        return ret;
    if (!S.armed) {
        VBLANKS++;
        return ret;
    }
    if (FLAGS & 0x80) {
        S.gap++;
    } else {                                /* this frame's step is done: wait here, before the main loop goes on */
        next_bundle();
        if (!S.seats) {
            S.armed = 0;
            return ret;
        }
        S.framed = 1;                       /* only now: a vblank-in latched during the wait preempts us above */
    }
    rx();
    *r = S.recs;
    *p = S.ports;
    return ret;
}

/* In place of the pad step 0x0600731A, called from the gameplay vblank-in once per game step (never during loads). */
void hook_step(void)
{
    int i;

    if (!S.armed) {
        PAD_STEP();
        return;
    }
    if (!S.framed) {                        /* a vblank-in latched while a stall had interrupts masked: no game frame */
        S.spurious++;
        return;
    }
    S.framed = 0;
    if (S.run && S.gap < 9)
        S.drops += S.gap;
    S.gap = 0;
    next_bundle();                          /* normally already there: the vblank-out before waited for it */
    if (!S.seats) {                         /* the call dropped: the real pads from the next vblank-out on */
        S.armed = 0;
        PAD_STEP();
        return;
    }
    for (i = 0; i < S.seats; i++)
        S.recs[i].data = (unsigned short)~S.q[S.run % QN][i];
    for (i = 0; i < PLAYERS * 8; i++)
        KEYCFG[i] = (unsigned char)(i & 7);     /* the game's default mapping on every console */
    REC_PTR = S.recs;
    PORT_PTR = S.ports;
    VBLANKS++;
    PAD_STEP();
    if (PER_WAIT)
        PER_WAIT--;
    S.run++;
}

/* In place of the gameplay vblank handlers: in a session a vblank-out releases a frame and the next vblank-in is its
   step; vblanks the SCU held across a masked wait, or a vblank-in inside the vblank-out, never reach the game. */
void hook_vbi(void)
{
    if (S.armed && (S.in_vbo || (!S.framed && (FLAGS & 2))))
        return;
    VBI_PLAY();
}

void hook_vbo(void)
{
    if (S.armed && S.framed && !(FLAGS & 0x80))
        return;
    S.in_vbo = 1;
    VBO_PLAY();
    S.in_vbo = 0;
}

/* In place of the file load in the overlay dispatcher 0x0600443C. The movie player leaves timing-dependent buffers
   behind, which later overlays read uninitialised, so the overlay area is cleared after it. The first overlay after
   the movie (the title) is where a session's lockstep begins: before it, each console answers its own save prompt
   and movie with its own pad. */
int hook_ovl(const char *name, void *addr)
{
    unsigned long *p;
    int i;

    if (S.last_ovl == DEMO_NAME && addr == OVL_BASE) {
        for (p = OVL_BASE; p < OVL_CLEAR; p++)
            *p = 0;
        if (S.seats && !S.armed) {
            for (i = 0; i < 12; i++)
                S.recs[i].size = i < S.seats ? 2 : 0;
            for (i = 0; i < 12; i++)
                S.recs[i].data = 0xFFFF;
            S.ports[0] = 0x10;              /* a six-player tap on port 1, nothing on port 2 */
            S.ports[1] = PLAYERS;
            S.ports[2] = 0xF0;
            while (rd(LSR) & 1)
                (void)rd(RBR);
            S.up_run = ~0UL;
            S.lo = NONE;
            VBLANKS = 0;                    /* bss the game leaves to power-on RAM: here, the switchboard's */
            S.framed = 1;
            S.armed = 1;
        }
    }
    S.last_ovl = name;
    return LOAD_FILE(name, addr);
}

/* In place of the GFS_NwFread in the game's background read 0x06009262 (character and stage data in VS, GAME, TVS,
   ST*): in a session the read completes here, as LOAD_FILE's does, so no console spends game steps waiting on its CD. */
int hook_nwfread(void *h, int sectors, void *buf, int bytes)
{
    int ret = NW_FREAD(h, sectors, buf, bytes), mode, got;

    if (S.armed) {
        do {
            NW_EXEC(h);
            NW_STAT(h, &mode, &got);
        } while (mode != 0 && !(mode == 1 && got >= bytes));      /* LOAD_FILE's own test */
    }
    return ret;
}

/* In place of the IP's jsr to 0KRNL.BIN's entry: zero the RAM the switchboard and the XBAND boot left, as a cold
   boot does, since the game reads some RAM it never writes. The stack may be in low RAM (the LOADER's launch). */
void hook_boot(void)
{
    unsigned long *p, *top = (unsigned long *)0x00300000, sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    if (sp >= 0x00200000 && sp < 0x00300000)
        top = (unsigned long *)((sp - 0x400) & ~3UL);
    for (p = (unsigned long *)0x0601D6A4; p < (unsigned long *)0x06100000; p++)
        *p = 0;
    for (p = (unsigned long *)0x00200000; p < top; p++)
        *p = 0;
    ((void (*)(void))0x06004000)();
}

/* In place of the boot's srand(RTC day/hour/second) at 0x06004094: every console in a session seeds alike. */
void hook_srand(unsigned long seed)
{
    unsigned long d = MAILBOX[1];
    int n = (d >> 8) & 0xFF;

    S.rtc_seed = seed;
    if ((d >> 16) == 0x4C53 && (d & 0xFF) == 2 && n >= 1 && n <= PLAYERS) {
        S.seats = (unsigned char)n;
        S.extra = 0xFF;
        while (n--)
            S.extra <<= 1;
        seed = MAILBOX[0];
    }
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    RNG_STATE = seed;
}
