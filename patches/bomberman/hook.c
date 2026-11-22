/* Saturn Bomberman (USA) MK-81070 V1.003: online play from the offline multitap battle (NOTES.md).
 * Wire format and pacing: helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed). */

typedef struct {
    unsigned char id, size;
    unsigned short data;            /* active low, as SBL delivers it */
} per_rec;

typedef int (*getper_fn)(per_rec **recs, unsigned char **ports);
#define SBL_GETPER ((getper_fn)0x06098EA4)
#define GAME_STEP  ((void (*)(void))0x06029364)     /* input task: raw pad tables -> the logical set */

#define SEED       (*(volatile unsigned long *)0x06005FFC)   /* START's seed, left by the switchboard (XOS_LOCAL_SEED) */
#define LOGICAL    ((volatile unsigned short *)0x26006070)   /* 12 pads, active high */
#define TICKS      (*(volatile unsigned long *)0x26006038)   /* the vblank pad read's count */
#define RNG        ((const unsigned long *)0x060BF4F4)       /* index, then 55 words */
#define DRAW_END   (*(volatile unsigned long *)0x2600603C)   /* set by the VDP1 draw-end interrupt (0x4D) */
#define KICK       30               /* fields after a stall that set DRAW_END again */

#define UART       ((volatile unsigned char *)0x25895001)    /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define SYNC   0xA5
#define STALL  0x80
#define VALID  0x40
#define QN     8                    /* bundles held; the helper never sends one QN or more past our run */

/* Loaded with the file, so 0 at boot; S is not (hook.ld) and start() clears it. */
static unsigned char started __attribute__((section(".data")));

/* Byte fields first: SH-2 reaches them only at displacements 0-15. */
static struct {
    unsigned char seats, local, st, rem, k, c, extra, kick;   /* seats 0: play as the stock disc */
    unsigned short stalls, drops, rx_bad;
    unsigned long run, rx_next, tick_prev;
    unsigned char q[QN][8], last[8], cur[8];
    per_rec recs[12];
    unsigned char ports[4];
} S;

static unsigned char rd(int r)
{
    unsigned char v = UART[r];
    QUIRK = 0;
    return v;
}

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

static void rx_byte(unsigned char b)
{
    int i;

    if (S.st == 0) {
        S.st = b == SYNC;
    } else if (S.st == 1) {
        if (b == (unsigned char)S.rx_next && S.rx_next - S.run < QN) {
            S.c = chk(0x5A, b);
            S.st = 2;
        } else if (b != SYNC) {
            S.st = 0;
        }
    } else if (S.st == 2) {
        S.st = 0;
        if (b & S.extra) {
            S.rx_bad++;
            return;
        }
        S.rem = b;
        S.c = chk(S.c, b);
        for (i = 0; i < 8; i++)
            S.cur[i] = S.last[i];
        S.k = 0;
        S.st = b ? 3 : 4;
    } else if (S.st == 3) {
        while (!(S.rem & 1)) {
            S.rem >>= 1;
            S.k++;
        }
        S.cur[S.k++] = b;
        S.rem >>= 1;
        S.c = chk(S.c, b);
        if (!S.rem)
            S.st = 4;
    } else {
        S.st = 0;
        if (b != S.c) {
            S.rx_bad++;
            return;
        }
        for (i = 0; i < 8; i++)
            S.q[S.rx_next % QN][i] = S.last[i] = S.cur[i];
        S.rx_next++;
    }
}

/* Only ever with interrupts masked, or from the vblank interrupt itself. */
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

static void send_up(unsigned char info)
{
    unsigned char p[5];
    unsigned long sr, v;
    int i;

    switch (S.run & 3) {
    case 0:
        for (v = 0, i = 0; i < 56; i++)
            v += RNG[i];
        v ^= v >> 16;
        v ^= v >> 8;
        break;
    case 1: v = S.stalls; break;
    case 2: v = S.drops; break;
    default: v = S.rx_bad;
    }
    p[0] = SYNC;
    p[1] = (unsigned char)S.run;
    p[2] = S.local;
    p[3] = info | VALID | (v & 0x3F);
    p[4] = chk(chk(chk(0x5A, p[1]), p[2]), p[3]);
    sr = mask_irq();
    for (i = 20000; i && !(rd(LSR) & 0x20); i--)
        ;
    for (i = 0; i < 5; i++) {
        UART[THR] = p[i];
        QUIRK = 0;
    }
    restore_irq(sr);
}

static void start(void)
{
    unsigned long seed = SEED;
    int i, n = (seed >> 8) & 0xFF;

    started = 1;
    SEED = 0;                       /* a warm reset must not find it again */
    for (i = 0; i < (int)sizeof(S); i++)
        ((unsigned char *)&S)[i] = 0;
    if ((seed >> 16) != 0x4C53 || (seed & 0xFF) != 1 || n < 1 || n > 8)
        return;
    S.seats = (unsigned char)n;
    S.extra = 0xFF;
    for (i = 0; i < 12; i++) {
        if (i < n) {
            S.extra <<= 1;
            S.recs[i].size = 2;
            S.recs[i].data = 0xFFFF;
        }
    }
    S.ports[0] = S.ports[2] = 0x10;
    S.ports[1] = n < 6 ? n : 6;
    S.ports[3] = n > 6 ? n - 6 : 0;
    while (rd(LSR) & 1)
        (void)rd(RBR);
}

/* With every interrupt masked: the whole game, its interrupt work included, is frozen while this waits. */
static void wait_bundle(void)
{
    unsigned short spins = 0;

    S.stalls++;
    S.kick = KICK;
    send_up(STALL);                         /* earns the helper's budget for this bundle */
    for (;;) {
        rx();
        if (S.rx_next > S.run)
            return;
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            return;
        }
        if (++spins == 0x2000) {            /* about 30 ms of A-bus polls; nothing else counts while masked */
            spins = 0;
            send_up(STALL);
        }
    }
}

/* Called in place of SBL's per-get from the game's vblank-out pad read (0x06007454). */
int hook_getper(per_rec **r, unsigned char **p)
{
    int ret = SBL_GETPER(r, p);
    unsigned char b;

    if (!started)
        start();
    if (!S.seats || !*r)
        return ret;
    b = (*r)[0].size ? (unsigned char)~((*r)[0].data >> 8) : 0;
    S.local = (b & 0xF0) == 0xF0 ? b & 0x3F : b;
    rx();
    if (S.rx_next <= S.run) {               /* before this field is counted: a stall costs no game time */
        unsigned long sr = mask_irq();
        wait_bundle();
        restore_irq(sr);
    }
    if (S.kick) {                           /* the intro movie clears the flag, then waits for a draw end a stall */
        S.kick--;                           /* already let through: it would wait forever */
        DRAW_END = 1;
    }
    *r = S.recs;
    *p = S.ports;
    return ret;
}

/* Called in place of 0x06029364 by the game's input task, once per game frame (never during loads). */
void hook_step(void)
{
    unsigned long sr;
    int i;

    GAME_STEP();
    if (!S.seats)
        return;
    if (S.run && TICKS - S.tick_prev - 2 < 7)
        S.drops++;
    send_up(0);
    sr = mask_irq();
    rx();
    if (S.rx_next <= S.run)
        wait_bundle();
    restore_irq(sr);
    if (!S.seats)
        return;
    for (i = 0; i < S.seats; i++)
        LOGICAL[i] = (unsigned short)(S.q[S.run % QN][i] << 8);
    S.run++;
    S.tick_prev = TICKS;
}
